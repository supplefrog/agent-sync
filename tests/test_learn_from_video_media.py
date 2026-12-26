"""learn-from-video media tools on small synthetic recordings. Needs FFmpeg, ffprobe and Pillow."""
import hashlib
import inspect
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'learn-from-video' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

from PIL import Image  # noqa: E402

import media_common  # noqa: E402
import slice_clip  # noqa: E402
import source_ready  # noqa: E402
from capture_frames import capture, scene_seconds  # noqa: E402
from frame_sheet import make_sheet, stamp  # noqa: E402
from map_timeline import map_timeline  # noqa: E402
from media_common import probe_media, stream_time_bounds  # noqa: E402
from scout_video import scout  # noqa: E402
from slice_clip import slice_batch, slice_media  # noqa: E402

H264 = ('-c:v', 'libx264', '-pix_fmt', 'yuv420p')


def cli(script, *args):
    return subprocess.run([sys.executable, '-B', str(SCRIPTS / script), *map(str, args)],
                          capture_output=True, text=True, encoding='utf-8', timeout=60)


def lavfi(graph):
    return '-f', 'lavfi', '-i', graph


def ffmpeg(output, *args):
    """Encode one fixture; a failure is a broken fixture, never a skipped test."""
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *args, '-y', str(output)],
                   capture_output=True, check=True, timeout=40)


def receipt_in(folder):
    return json.loads((folder / 'capture.json').read_text(encoding='utf-8'))


class SceneFixture(unittest.TestCase):
    """A 28s recording with cuts at 2, 4, 6, 8s and silence from 10 to 26s; no tool may modify it."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='lesson media ')
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.media = cls.root / 'lesson with scenes.mp4'
        luma = 'if(lt(T,2),16,if(lt(T,4),235,if(lt(T,6),16,if(lt(T,8),235,30))))'
        ffmpeg(cls.media,
               *lavfi(f"nullsrc=s=96x64:r=10:d=28,geq=lum='{luma}':cb=128:cr=128"),
               *lavfi(r'sine=duration=28,volume=0:enable=between(t\,10\,26)'), *H264, '-c:a', 'aac')
        cls.source_hash = hashlib.sha256(cls.media.read_bytes()).hexdigest()
        cls.source_mtime = cls.media.stat().st_mtime_ns

    def tearDown(self):
        self.assertEqual(hashlib.sha256(self.media.read_bytes()).hexdigest(), self.source_hash)
        self.assertEqual(self.media.stat().st_mtime_ns, self.source_mtime)

    def batch(self, media, report, folder, **options):
        """Save a timeline report as a manifest, then slice it like the documented workflow."""
        manifest = self.root / f'{folder}.json'
        manifest.write_text(json.dumps(report), encoding='utf-8')
        return slice_batch(media, manifest, self.root / folder, **options)


class TimelineTests(SceneFixture):
    def test_silent_slides_still_get_packets(self):
        # Silent 18s 3-slide video never returns empty packets and covers [0, 18].
        silent_slides = self.root / 'silent_slides.mp4'
        luma3 = 'if(lt(T,6),16,if(lt(T,12),128,235))'
        ffmpeg(silent_slides,
               *lavfi(f"nullsrc=s=96x64:r=10:d=18,geq=lum='{luma3}':cb=128:cr=128"),
               *lavfi('anullsrc=r=16000:cl=mono'), '-t', '18', *H264, '-c:a', 'aac')
        srep = map_timeline(silent_slides, min_silence=15, packet_duration=30, overlap=0)
        self.assertTrue(srep['packets'], srep)
        self.assertEqual(srep['packets'][0]['mode'], 'native_video')
        self.assertEqual(srep['packets'][0]['start'], 0)
        self.assertAlmostEqual(srep['packets'][-1]['end'], 18, delta=0.2)

    def test_video_only_recording_never_gets_audio_packets(self):
        # Video-only recording (no audio track) never assigns audio_plus_keyframes and slices cleanly.
        vid_only = self.root / 'video_only.mp4'
        ffmpeg(vid_only, *lavfi('color=c=black:s=96x64:r=10:d=6'), *H264)
        vrep = map_timeline(vid_only, packet_duration=10, overlap=0)
        self.assertFalse(vrep['streams']['has_audio'])
        self.assertTrue(all(p['mode'] == 'native_video' for p in vrep['packets']), vrep)

    def test_typing_motion_is_promoted_to_native_video(self):
        # Low-scene-score continuous typing/cursor motion is promoted to native_video by freezedetect.
        typing = self.root / 'typing_demo.mp4'
        ffmpeg(typing,
               *lavfi('testsrc2=size=160x90:rate=10:duration=8'), *lavfi('sine=duration=8'), *H264, '-c:a', 'aac')
        trep = map_timeline(typing, packet_duration=20, overlap=0)
        self.assertTrue(trep['motion_windows'], trep)
        self.assertTrue(any(p['mode'] == 'native_video' for p in trep['packets']), trep)

    def test_subframe_gaps_and_unscanned_skips_are_reported(self):
        # Sub-50ms gap accounting & --skip-scene honest skipped_spans reason.
        tail_wav = self.root / 'tail_30ms.wav'
        ffmpeg(tail_wav, *lavfi(r'sine=duration=1.03,volume=0:enable=between(t\,1.0\,1.03)'))
        wrep = map_timeline(tail_wav, min_silence=0.02, packet_duration=10, overlap=0)
        covered_end = max([*(p['end'] for p in wrep['packets']), *(s['end'] for s in wrep['skipped_spans'])])
        self.assertAlmostEqual(covered_end, wrep['duration_seconds'], delta=1e-4)

        unscanned = map_timeline(self.media, min_silence=15, skip_scene=True)
        self.assertTrue(unscanned['skipped_spans'], unscanned)
        self.assertEqual(unscanned['skipped_spans'][0]['reason'], 'silence_visuals_not_scanned')

    def test_delayed_audio_silence_is_not_shifted_twice(self):
        # Delayed-audio MP4 (5s offset, internal silence at container 8..11, active speech 11..15):
        # silence_intervals must NOT double-count audio_start (would wrongly mark 13..15 silent and drop speech!).
        a_wav = self.root / 'delayed_audio_src.wav'
        ffmpeg(a_wav,
               *lavfi('sine=f=440:d=3'), *lavfi('anullsrc=r=16000:cl=mono:d=3'), *lavfi('sine=f=440:d=4'),
               '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]')
        delayed_sil_mp4 = self.root / 'delayed_sil.mp4'
        ffmpeg(delayed_sil_mp4,
               *lavfi('color=c=gray:s=96x64:r=2:d=15'), '-itsoffset', '5.0', '-i', str(a_wav), '-map', '0:v:0',
               '-map', '1:a:0', *H264, '-c:a', 'aac')
        ds_rep = map_timeline(delayed_sil_mp4, min_silence=2.0, packet_duration=20, overlap=0)
        # Active speech 11..15 must be covered (NOT dropped into silent_breaks)!
        self.assertTrue(any(p['start'] <= 11.5 and p['end'] >= 14.8 for p in ds_rep['packets']), ds_rep)
        self.assertTrue(any(7.7 <= s['start'] <= 8.3 and 10.7 <= s['end'] <= 11.3 for s in ds_rep['silent_breaks']), ds_rep)

    def test_small_stream_skew_keeps_audio_mode(self):
        # 0.20s audio/video edge skew (within 0.25s tolerance) stays audio_plus_keyframes (not flipped to native_video).
        skew20 = self.root / 'skew20.mp4'
        ffmpeg(skew20,
               *lavfi('color=c=black:s=64x64:r=5:d=10.2'), *lavfi('sine=f=440:d=10.0'), *H264, '-c:a', 'aac')
        sk20_rep = map_timeline(skew20, packet_duration=4, overlap=0)
        self.assertTrue(all(p['mode'] == 'audio_plus_keyframes' for p in sk20_rep['packets']), sk20_rep)

    def test_real_tone_after_silence_is_kept(self):
        # Real 100ms terminal tone after silence in PCM MKV (1s tone + 4s silence + 0.10s tone) is NOT erased!
        pcm_tail = self.root / 'pcm_real_tail.mkv'
        ffmpeg(pcm_tail,
               *lavfi('sine=f=440:d=1'), *lavfi('anullsrc=r=16000:cl=mono:d=4'), *lavfi('sine=f=880:d=0.10'),
               '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]', '-c:a', 'pcm_s16le')
        pt_rep = map_timeline(pcm_tail, min_silence=2.0, packet_duration=10, overlap=0)
        self.assertTrue(any(p['end'] >= 5.08 and p['start'] >= 4.95 for p in pt_rep['packets']), pt_rep)

    def test_mapper_finds_silence_clusters_and_overlapping_packets(self):
        path = self.root / 'mapped timeline.json'
        args = [self.media, '--output', path, '--packet-duration', 3, '--overlap', .5]
        result = cli('map_timeline.py', *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        original = path.read_bytes()
        report = json.loads(original)
        self.assertEqual(report['duration_seconds'], 28)
        self.assertEqual(len(report['silent_breaks']), 1)
        pause = report['silent_breaks'][0]
        self.assertAlmostEqual(pause['start'], 10, delta=.15)
        self.assertAlmostEqual(pause['end'], 26, delta=.15)
        self.assertAlmostEqual(pause['duration'], 16, delta=.15)
        self.assertEqual(len(report['active_segments']), 2)
        self.assertEqual(report['scene_changes'], [2, 4, 6, 8])
        self.assertEqual(report['high_activity_windows'], [
            {'start': 1, 'end': 9, 'duration': 8, 'scene_change_count': 4}])
        packets = report['packets']
        self.assertEqual({packet['mode'] for packet in packets}, {'native_video', 'audio_plus_keyframes'})
        self.assertTrue(all(0 < packet['duration'] <= 3 for packet in packets))
        self.assertEqual(packets[1]['start'], packets[0]['end'] - .5)
        self.assertEqual(packets[-1]['start'], pause['end'])
        # Existing manifest path must be protected against silent overwrite.
        self.assertEqual(cli('map_timeline.py', *args).returncode, 1)
        self.assertEqual(path.read_bytes(), original)

    def test_mapper_preserves_silent_visual_demonstration(self):
        silent_demo = self.root / 'silent demo.mp4'
        luma = 'if(lt(T,16),16,if(lt(T,18),235,if(lt(T,20),16,if(lt(T,22),235,30))))'
        ffmpeg(silent_demo,
               *lavfi(f"nullsrc=s=96x64:r=10:d=34,geq=lum='{luma}':cb=128:cr=128"),
               *lavfi(r'sine=duration=34,volume=0:enable=between(t\,10\,30)'), *H264, '-c:a', 'aac')
        report = map_timeline(silent_demo, min_silence=15, packet_duration=20, overlap=0)
        self.assertTrue(report['high_activity_windows'])
        native_packets = [p for p in report['packets'] if p['mode'] == 'native_video']
        self.assertTrue(any(p['start'] <= 16 and p['end'] >= 22 for p in native_packets), report)

    def test_mapper_skip_scene_and_custom_silence_duration(self):
        report = map_timeline(self.media, min_silence=16.5, skip_scene=True)
        self.assertEqual(report['silent_breaks'], [])
        self.assertEqual(report['scene_changes'], [])
        self.assertEqual(report['high_activity_windows'], [])
        self.assertEqual(report['packets'], [
            {'start': 0, 'end': 28, 'duration': 28, 'mode': 'audio_plus_keyframes'}])

    def test_mapper_rejects_reference_inputs_and_output_aliases(self):
        disguised = self.root / 'disguised.mp4'
        disguised.write_text(f"ffconcat version 1.0\nfile '{self.media.name}'\n", encoding='utf-8')
        output = self.root / 'rejected.json'
        self.assertEqual(cli('map_timeline.py', disguised, '--output', output).returncode, 1)
        self.assertFalse(output.exists())
        alias = self.root / 'media alias.json'
        alias.hardlink_to(self.media)
        self.assertEqual(cli('map_timeline.py', self.media, '--output', alias).returncode, 1)
        self.assertEqual(hashlib.sha256(alias.read_bytes()).hexdigest(), self.source_hash)

    def test_mapper_quiet_qa_threshold_and_captions_guard(self):
        # Static slide: 0-2s normal tone (-20 dB default sine), 2-6s quiet -44 dB off-mic Q&A
        # (dropped under old -40 dB default, kept under new -48 dB default),
        # 6-10s dead silence with captions (kept when --captions is supplied, skipped without it).
        qa_media = self.root / 'quiet_qa.mp4'
        ffmpeg(qa_media,
               *lavfi('color=c=navy:size=160x90:rate=5:duration=10'), *lavfi('sine=f=440:d=2'),
               *lavfi('sine=f=660:d=4,volume=-24dB'), *lavfi('anullsrc=r=44100:cl=mono:d=4'), '-filter_complex',
                '[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]', '-map', '0:v:0', '-map', '[a]', *H264, '-c:a', 'aac')
        old_default = map_timeline(qa_media, silence_db=-40, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(s['start'] <= 2.5 and s['end'] >= 5.5 for s in old_default['skipped_spans']), old_default)

        no_cap = map_timeline(qa_media, min_silence=2.0, packet_duration=20, overlap=0)
        # Quiet -44 dB speech [2..6] is preserved in packets; only true silence [6..10] is skipped.
        self.assertFalse(no_cap['captions_applied'])
        self.assertTrue(any(p['start'] <= 2.5 and p['end'] >= 5.5 for p in no_cap['packets']), no_cap)
        self.assertTrue(any(s['start'] >= 5.5 and s['end'] >= 9.5 for s in no_cap['skipped_spans']), no_cap)

        vtt = self.root / 'qa_caps.vtt'
        # Multi-cue Q&A with natural 1s inter-cue pauses must merge into ONE continuous packet (no micro-packet shatter).
        vtt.write_text(
            'WEBVTT\n\n'
            '00:00:06.200 --> 00:00:07.000\nAudience question part one.\n\n'
            '00:00:07.800 --> 00:00:08.500\nAudience question part two.\n\n'
            '00:00:09.100 --> 00:00:09.900\nSpeaker clarifies edge case.\n',
            encoding='utf-8',
        )
        with_cap = map_timeline(qa_media, min_silence=2.0, packet_duration=20, overlap=0, captions=vtt)
        self.assertTrue(with_cap['captions_applied'])
        self.assertEqual(len(with_cap['packets']), 1, with_cap)
        self.assertEqual(with_cap['silent_breaks'], [], with_cap)
        self.assertEqual(with_cap['skipped_spans'], [], with_cap)


class SceneCaptureTests(SceneFixture):
    def test_mpegts_start_offset_does_not_shift_scene_times(self):
        # MPEG-TS with non-zero -output_ts_offset 50 detects transitions accurately without drift.
        ts_path = self.root / 'offset.ts'
        ffmpeg(ts_path,
               '-i', str(self.media), '-t', '10', '-c:v', 'libx264', '-c:a', 'aac', '-f', 'mpegts',
               '-output_ts_offset', '50')
        ts_scenes = scene_seconds(ts_path, 0.30, start=3.0, end=10.0, sample_fps=1.0)
        self.assertEqual(len(ts_scenes), 3, ts_scenes)
        for got, want in zip(ts_scenes, (4.0, 6.0, 8.0)):
            self.assertAlmostEqual(got, want, delta=0.25)

    def test_burst_keeps_last_settled_slide_and_early_cut(self):
        # Burst collapse keeps the LAST settled slide and opener does NOT suppress a cut at 1s.
        # Fixture: black 0-1s (luma 16), mid-gray 1-8s (luma 120), white flash 8-9s (235),
        # black flash 9-10s (16), bright-gray settled slide 10-16s (190).
        burst_vid = self.root / 'bursts.mp4'
        luma_b = 'if(lt(T,1),16,if(lt(T,8),120,if(lt(T,9),235,if(lt(T,10),16,190))))'
        ffmpeg(burst_vid, *lavfi(f"nullsrc=s=96x64:r=10:d=16,geq=lum='{luma_b}':cb=128:cr=128"), *H264)
        bout = self.root / 'burst_frames'
        bres = cli('capture_frames.py', burst_vid, '--scene-threshold', 0.25, '--min-gap', 3.0,
                   '--output', bout, '--reason', 'Verify settled slide capture')
        self.assertEqual(bres.returncode, 0, bres.stdout + bres.stderr)
        brec = receipt_in(bout)
        # Must capture opener (0-1s), settled mid-gray (1-8s), AND settled bright-gray (10-16s) — NOT miss 1s or 10s!
        starts = [f['state_start_local_seconds'] for f in brec['frames']]
        self.assertEqual(len(starts), 3, brec)
        self.assertAlmostEqual(starts[0], 0.0, delta=0.2)
        self.assertAlmostEqual(starts[1], 1.0, delta=0.2)
        self.assertAlmostEqual(starts[2], 10.0, delta=0.2)
        self.assertTrue(brec['omitted_candidates'], brec)

    def test_late_video_stream_reports_container_time(self):
        # Late-starting video stream (start_time=5s on container clock, cut at container t=13s -> reports ~13s).
        late_mkv = self.root / 'late_clock.mkv'
        luma_late = 'if(lt(T,8),16,235)'
        ffmpeg(late_mkv,
               '-itsoffset', '5.0', *lavfi(f"nullsrc=s=96x64:r=10:d=12,geq=lum='{luma_late}':cb=128:cr=128"),
               *lavfi('sine=duration=17'), *H264, '-c:a', 'pcm_s16le')
        late_cuts = scene_seconds(late_mkv, 0.30, start=0.0, end=17.0, sample_fps=1.0)
        self.assertTrue(any(abs(t - 13.0) <= 0.5 for t in late_cuts), late_cuts)

    def test_equal_luminance_colors_stay_distinct(self):
        # Equal-luminance color slides (red vs green, both ~76 luma) are kept distinct by RGB perceptual dedup.
        color_vid = self.root / 'isoluminant.mp4'
        ffmpeg(color_vid,
               *lavfi('color=c=0xff0000:s=96x64:r=10:d=2'), *lavfi('color=c=0x008000:s=96x64:r=10:d=2'),
               '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', *H264)
        col_out = self.root / 'color_frames'
        cres = cli('capture_frames.py', color_vid, '--scene-times', 2.0, '--min-gap', 0,
                   '--output', col_out, '--reason', 'Color dedup test')
        self.assertEqual(cres.returncode, 0, cres.stdout + cres.stderr)
        crec = receipt_in(col_out)
        self.assertEqual(len(crec['frames']), 2, crec)

    def test_brief_opener_and_closing_slide_survive(self):
        # Brief 0.12s opener and closing slide near EOF are both preserved accurately.
        edge_vid = self.root / 'edge_slides.mp4'
        ffmpeg(edge_vid,
               *lavfi('color=c=red:s=96x64:r=25:d=0.12'), *lavfi('color=c=white:s=96x64:r=25:d=1.84'),
               *lavfi('color=c=blue:s=96x64:r=25:d=0.04'), '-filter_complex',
                '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]', '-map', '[v]', *H264)
        edge_out = self.root / 'edge_frames'
        eres = cli('capture_frames.py', edge_vid, '--scene-times', 0.12, 1.96, '--min-gap', 0,
                   '--settle-seconds', 0.0, '--output', edge_out, '--reason', 'Opener and closing slide test')
        self.assertEqual(eres.returncode, 0, eres.stdout + eres.stderr)
        erec = receipt_in(edge_out)
        self.assertEqual(len(erec['frames']), 3, erec)

    def test_default_settle_keeps_brief_opener(self):
        # Default capture_frames --scene-threshold (0.5s settle, 1fps) preserves a brief 0.12s red opener before blue!
        brief_opener = self.root / 'brief_opener.mp4'
        ffmpeg(brief_opener,
               *lavfi('color=c=red:s=96x64:r=25:d=0.12'), *lavfi('color=c=blue:s=96x64:r=25:d=3.88'),
               '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', *H264)
        bo_out = self.root / 'brief_opener_frames'
        bo_res = cli('capture_frames.py', brief_opener, '--scene-threshold', 0.30,
                     '--output', bo_out, '--reason', 'Verify default opener preservation')
        self.assertEqual(bo_res.returncode, 0, bo_res.stdout + bo_res.stderr)
        bo_rec = receipt_in(bo_out)
        self.assertEqual(len(bo_rec['frames']), 2, bo_rec)
        self.assertEqual(bo_rec['frames'][0]['requested_local_seconds'], 0.0)

    def test_delayed_video_mpegts_frames_match_container_time(self):
        # Delayed-video MPEG-TS (audio 0..12, video delayed +5s: red 5..8, blue 8..12):
        # capture_frames extracts RED at 5.5s and BLUE at 8.5s, and --with-keyframes succeeds!
        rb_mp4 = self.root / 'rb.mp4'
        ffmpeg(rb_mp4,
               *lavfi('color=c=red:s=64x64:r=10:d=3'), *lavfi('color=c=blue:s=64x64:r=10:d=4'), '-filter_complex',
                '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', *H264)
        ts_dv = self.root / 'delayed_vid.ts'
        ffmpeg(ts_dv,
               '-itsoffset', '5.0', '-i', str(rb_mp4), *lavfi('sine=f=440:d=12'), '-map', '0:v:0', '-map', '1:a:0',
               *H264, '-c:a', 'aac', '-output_ts_offset', '50', '-f', 'mpegts')
        dv_frames = self.root / 'dv_frames'
        dv_res = cli('capture_frames.py', ts_dv, '--times', 5.5, 8.5, '--output', dv_frames, '--reason', 'TS delayed video')
        self.assertEqual(dv_res.returncode, 0, dv_res.stdout + dv_res.stderr)
        with Image.open(dv_frames / 'frame-001.png') as im1, Image.open(dv_frames / 'frame-002.png') as im2:
            r1, _, b1 = im1.convert('RGB').getpixel((32, 32))
            r2, _, b2 = im2.convert('RGB').getpixel((32, 32))
        self.assertGreater(r1, 200)
        self.assertLess(b1, 50)
        self.assertGreater(b2, 200)
        self.assertLess(r2, 50)

    def test_closing_slide_after_last_sample_is_captured(self):
        # Closing slide regression check: 4.08s red + 0.52s blue at 25fps preserves BOTH opener AND closing blue slide!
        tail_blue = self.root / 'tail_blue.mp4'
        ffmpeg(tail_blue,
               *lavfi('color=c=red:s=64x64:r=25:d=4.08'), *lavfi('color=c=blue:s=64x64:r=25:d=0.52'),
               '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', *H264)
        tb_out = self.root / 'tail_blue_frames'
        tb_res = cli('capture_frames.py', tail_blue, '--scene-threshold', 0.30,
                     '--output', tb_out, '--reason', 'Verify closing slide preservation')
        self.assertEqual(tb_res.returncode, 0, tb_res.stdout + tb_res.stderr)
        tb_rec = receipt_in(tb_out)
        self.assertEqual(len(tb_rec['frames']), 2, tb_rec)
        with Image.open(tb_out / tb_rec['frames'][1]['file']) as im_end:
            r_end, _, b_end = im_end.convert('RGB').getpixel((32, 32))
        self.assertGreater(b_end, 200)
        self.assertLess(r_end, 50)

    def test_capture_scene_bounds_deduplication_gap_and_frame_limit(self):
        # Scene mode now seeds the opening visual state at --start, settles by 0.5s, records returns in
        # slide_timeline, flags truncation honestly, and refuses silent 0-frame success when seeding is off.
        out_dedup = self.root / 'deduplicated'
        res = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 1, '--end', 9,
                  '--min-gap', 0, '--source-origin', 100, '--output', out_dedup, '--reason', 'Inspect transitions')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        receipt = receipt_in(out_dedup)
        self.assertTrue(receipt['source_size_mtime_unchanged'])
        self.assertFalse(receipt['truncated'])
        # Opener at --start=1 is captured immediately at 1.0 (not settled past), while transition cuts settle +0.5s.
        self.assertEqual([f['requested_local_seconds'] for f in receipt['frames']], [1.0, 2.5, 8.5])
        self.assertEqual([f['requested_source_seconds'] for f in receipt['frames']], [101.0, 102.5, 108.5])
        self.assertEqual(len(list(out_dedup.glob('*.png'))), 3)
        # Slide returns at 4s (back to luma=16) and 6s (back to luma=235) are recorded in slide_timeline!
        returns = [entry for entry in receipt['slide_timeline'] if entry['is_return']]
        self.assertEqual(len(returns), 2, receipt['slide_timeline'])

        # Static single-slide window captures the opening visible slide instead of 0 frames.
        out_static = self.root / 'static_slide'
        res_static = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 11, '--end', 14,
                         '--output', out_static, '--reason', 'Static slide check')
        self.assertEqual(res_static.returncode, 0, res_static.stdout + res_static.stderr)
        static_receipt = receipt_in(out_static)
        self.assertEqual(len(static_receipt['frames']), 1)

        # Explicitly disabling start seeding on a static window fails loudly instead of exiting 0 with [].
        out_noseed = self.root / 'no_seed_empty'
        res_noseed = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 11, '--end', 14,
                         '--no-seed-start', '--output', out_noseed, '--reason', 'Expect failure on zero frames')
        self.assertEqual(res_noseed.returncode, 1)

        # Frame limit sets truncated=True and scanned_until_seconds honestly.
        out_lim = self.root / 'limited'
        res_lim = cli('capture_frames.py', self.media, '--scene-threshold', .30, '--start', 1, '--end', 9,
                      '--min-gap', 0, '--max-frames', 1, '--output', out_lim, '--reason', 'Limit check')
        self.assertEqual(res_lim.returncode, 0, res_lim.stdout + res_lim.stderr)
        lim_receipt = receipt_in(out_lim)
        self.assertTrue(lim_receipt['truncated'])
        self.assertEqual(len(lim_receipt['frames']), 1)
        self.assertLess(lim_receipt['scanned_until_seconds'], 9.0)


class SliceTests(SceneFixture):
    def test_one_command_middle_tier_and_bad_manifests(self):
        # One-command middle tier (--with-keyframes --audio-ext .m4a) + empty/non-contiguous manifest rejection.
        mt_manifest = self.root / 'mt-manifest.json'
        mt_data = map_timeline(self.media, packet_duration=10, overlap=1)
        mt_manifest.write_text(json.dumps(mt_data), encoding='utf-8')
        mt_out = self.root / 'mt-batch'
        mt_receipt = self.root / 'mt-receipt.json'
        mt_res = cli('slice_clip.py', self.media, '--batch-manifest', mt_manifest, '--output-dir', mt_out,
                     '--with-keyframes', '--audio-ext', '.m4a', '--receipt', mt_receipt)
        self.assertEqual(mt_res.returncode, 0, mt_res.stdout + mt_res.stderr)
        mt_rep = json.loads(mt_receipt.read_text(encoding='utf-8'))
        self.assertEqual(mt_rep['status'], 'sliced_batch_ready')
        audio_packets = [p for p in mt_rep['packets'] if p.get('recommended_mode') == 'audio_plus_keyframes']
        self.assertTrue(audio_packets, mt_rep)
        self.assertTrue(all(p['output'].endswith('.m4a') and p['keyframes']['frame_count'] >= 1 for p in audio_packets))

        empty_manifest = self.root / 'empty.json'
        empty_manifest.write_text(json.dumps({'packets': []}), encoding='utf-8')
        self.assertEqual(cli('slice_clip.py', self.media, '--batch-manifest', empty_manifest,
                             '--output-dir', self.root / 'empty-out').returncode, 1)

        gapped_manifest = self.root / 'gapped.json'
        gapped_manifest.write_text(json.dumps({'duration_seconds': 28, 'packets': [{'start': 0, 'end': 5}]}), encoding='utf-8')
        self.assertEqual(cli('slice_clip.py', self.media, '--batch-manifest', gapped_manifest,
                             '--output-dir', self.root / 'gapped-out').returncode, 1)

    def test_long_gop_mpegts_keeps_video_and_frames(self):
        # Long-GOP MPEG-TS (keyframes >15s apart): slice retains video, capture gets right frame, scene_seconds finds t=25.
        lgop_ts = self.root / 'long_gop.ts'
        luma_ts = 'if(lt(T,5),16,if(lt(T,25),180,74))'
        ffmpeg(lgop_ts,
               *lavfi(f"nullsrc=s=96x64:r=10:d=30,geq=lum='{luma_ts}':cb=128:cr=128"), *lavfi('sine=duration=30'),
               '-c:v', 'libx264', '-g', '250', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-f', 'mpegts')
        ts_slice = self.root / 'ts_slice.mp4'
        sres = slice_media(lgop_ts, ts_slice, start=12.0, duration=2.0)
        self.assertIsNotNone(sres['video'], sres)
        found_ts = scene_seconds(lgop_ts, 0.25, start=12.0, end=30.0, sample_fps=1.0)
        self.assertTrue(any(abs(t - 25.0) <= 0.5 for t in found_ts), found_ts)
        ts_frames = self.root / 'ts_frames'
        cres = cli('capture_frames.py', lgop_ts, '--times', 12.0, '--output', ts_frames, '--reason', 'Long-GOP TS check')
        self.assertEqual(cres.returncode, 0, cres.stdout + cres.stderr)
        with Image.open(ts_frames / 'frame-001.png') as im:
            luma_px = im.convert('L').getpixel((48, 32))
        self.assertAlmostEqual(luma_px, 180, delta=10)

    def test_short_audio_cannot_fill_a_longer_slice(self):
        # Short audio stream (5s audio in 12s video): requesting 10s audio slice must fail, not report ready!
        short_audio = self.root / 'short_audio.mkv'
        ffmpeg(short_audio,
               *lavfi('testsrc2=size=96x64:r=10:duration=12'), *lavfi('sine=duration=5'), '-c:v', 'libx264',
               '-c:a', 'pcm_s16le')
        with self.assertRaises(ValueError):
            slice_media(short_audio, self.root / 'short_fail.wav', start=0.0, duration=10.0, audio_only=True)

    def test_audio_outlasting_video(self):
        # Audio outlasts video (5s moving video + 9s audio): map_timeline -> slice_batch succeeds!
        av_tail = self.root / 'audio_outlasts_video.mp4'
        ffmpeg(av_tail,
               *lavfi('testsrc2=size=96x64:rate=10:duration=5'), *lavfi('sine=duration=9'), *H264, '-c:a', 'aac')
        av_man = self.root / 'av_tail.json'
        av_data = map_timeline(av_tail, packet_duration=4, overlap=0.5)
        av_man.write_text(json.dumps(av_data), encoding='utf-8')
        av_batch = slice_batch(av_tail, av_man, self.root / 'av_tail_out', workers=2, with_keyframes=True)
        self.assertEqual(av_batch['status'], 'sliced_batch_ready', av_batch)

    def test_matroska_short_audio_duration_tag(self):
        # Short audio in Matroska (12s video + 5s audio, duration only in tags.DURATION): map_timeline -> slice_batch succeeds!
        short_mkv = self.root / 'short_audio_r3.mkv'
        ffmpeg(short_mkv,
               *lavfi('color=c=black:s=96x64:r=10:d=12'), *lavfi('sine=duration=5'), *H264, '-c:a', 'pcm_s16le')
        mkv_data = map_timeline(short_mkv, packet_duration=15, overlap=0)
        self.assertLessEqual(mkv_data['streams']['audio_duration_seconds'], 5.2)
        mkv_batch = self.batch(short_mkv, mkv_data, 'short_mkv_out', workers=2)
        self.assertEqual(mkv_batch['status'], 'sliced_batch_ready', mkv_batch)

    def test_late_starting_audio(self):
        # Late-starting audio MP4 (5s offset in 10s video): map_timeline -> slice_batch succeeds!
        late_aud = self.root / 'late_audio.mp4'
        ffmpeg(late_aud,
               *lavfi('color=c=gray:s=96x64:r=10:d=10'), '-itsoffset', '5.0', *lavfi('sine=duration=5'), *H264,
               '-c:a', 'aac')
        la_data = map_timeline(late_aud, packet_duration=12, overlap=0)
        la_batch = self.batch(late_aud, la_data, 'late_aud_out', workers=2)
        self.assertEqual(la_batch['status'], 'sliced_batch_ready', la_batch)

    def test_eof_mux_skew(self):
        # Standard 10.03s MP4 EOF mux skew does not block map_timeline -> slice_batch.
        skew_mp4 = self.root / 'eof_skew.mp4'
        ffmpeg(skew_mp4,
               *lavfi('color=c=black:s=96x64:r=10:d=10.1'), *lavfi('sine=duration=10.03'), *H264, '-c:a', 'aac')
        sk_data = map_timeline(skew_mp4, packet_duration=10, overlap=0, skip_scene=True)
        sk_batch = self.batch(skew_mp4, sk_data, 'skew_out', workers=2)
        self.assertEqual(sk_batch['status'], 'sliced_batch_ready', sk_batch)

    def test_manifest_tail_gap_is_rejected(self):
        # Missing 0.5s tail in manifest is rejected by strict coverage check.
        tail_gap = self.root / 'tail_gap.json'
        tail_gap.write_text(json.dumps({'duration_seconds': 10.0, 'packets': [{'start': 0, 'end': 9.5}]}), encoding='utf-8')
        with self.assertRaises(ValueError):
            slice_batch(self.media, tail_gap, self.root / 'tail_gap_out')

    def test_webm_duration_tag_is_an_end_timestamp(self):
        # Delayed short video in WebM/MKV ([5, 10] inside 17s container): tags.DURATION is an end timestamp, not span.
        delayed_webm = self.root / 'delayed_vid.webm'
        ffmpeg(delayed_webm,
               '-itsoffset', '5.0', *lavfi('color=c=red:s=64x64:r=2:d=5'), *lavfi('sine=f=440:d=17'), '-map',
                '0:v:0', '-map', '1:a:0', '-c:v', 'libvpx', '-c:a', 'libopus')
        wb_probe = probe_media(delayed_webm)
        wb_v = next(s for s in wb_probe['streams'] if s['codec_type'] == 'video')
        v_start, v_end = stream_time_bounds(wb_v, wb_probe['format'])
        self.assertAlmostEqual(v_start, 5.0, delta=0.1)
        self.assertAlmostEqual(v_end, 10.0, delta=0.1)
        wb_rep = map_timeline(delayed_webm, packet_duration=20, overlap=0)
        self.assertAlmostEqual(wb_rep['streams']['video_end_seconds'], 10.0, delta=0.15)
        self.assertAlmostEqual(wb_rep['streams']['video_duration_seconds'], 5.0, delta=0.15)
        wb_batch = self.batch(delayed_webm, wb_rep, 'delayed_webm_out', workers=2)
        self.assertEqual(wb_batch['status'], 'sliced_batch_ready', wb_batch)

    def test_keyframes_survive_video_shorter_than_audio(self):
        # Video slightly shorter than audio (10s 2-slide video + 10.6s audio): --with-keyframes still extracts BOTH slides!
        short_vid = self.root / 'short_vid_kf.mp4'
        ffmpeg(short_vid,
               *lavfi('color=c=red:s=96x64:r=10:d=5'), *lavfi('color=c=blue:s=96x64:r=10:d=5'),
               *lavfi('sine=f=440:d=10.6'), '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
               '-map', '2:a:0', *H264, '-c:a', 'aac')
        sv_rep = map_timeline(short_vid, packet_duration=30, overlap=0)
        sv_batch = self.batch(short_vid, sv_rep, 'sv_out', workers=2, with_keyframes=True)
        self.assertEqual(sv_batch['status'], 'sliced_batch_ready', sv_batch)
        kf_counts = [p['keyframes']['frame_count'] for p in sv_batch['packets'] if 'keyframes' in p]
        self.assertTrue(kf_counts and sum(kf_counts) >= 2, sv_batch)

    def test_tiny_audio_tail_packet(self):
        # <20ms audio EOF tail (10.000s video + 10.015s audio) + terminal silence EOF pad never fail slice_batch.
        tiny_tail = self.root / 'tiny_tail.mp4'
        ffmpeg(tiny_tail,
               *lavfi('color=c=black:s=64x64:r=10:d=10.0'), *lavfi('sine=f=440:d=10.015'), *H264, '-c:a', 'aac')
        tt_man = self.root / 'tiny_tail.json'
        tt_man.write_text(json.dumps({
            'duration_seconds': 10.015,
            'packets': [
                {'start': 0.0, 'end': 10.0, 'mode': 'native_video'},
                {'start': 10.0, 'end': 10.015, 'mode': 'audio_plus_keyframes'},
            ],
            'skipped_spans': [],
        }), encoding='utf-8')
        tt_batch = slice_batch(tiny_tail, tt_man, self.root / 'tiny_tail_out', workers=2)
        self.assertEqual(tt_batch['status'], 'sliced_batch_ready', tt_batch)
        self.assertTrue(tt_batch['packets'][1]['output'].endswith('.m4a'), tt_batch)

    def test_overlap_keeps_late_video_as_mp4(self):
        # slice_batch(..., overlap=1.0) on late-starting moving video [5, 11] keeps native_video as .mp4!
        late_mov = self.root / 'late_mov.mp4'
        ffmpeg(late_mov,
               '-itsoffset', '5.0', *lavfi('testsrc2=size=96x64:rate=10:duration=6'), *lavfi('sine=f=440:d=11'),
               '-map', '0:v:0', '-map', '1:a:0', *H264, '-c:a', 'aac')
        lm_rep = map_timeline(late_mov, packet_duration=10, overlap=0)
        lm_batch = self.batch(late_mov, lm_rep, 'late_mov_out', workers=2, overlap=1.0)
        self.assertEqual(lm_batch['status'], 'sliced_batch_ready', lm_batch)
        self.assertTrue(any(p['output'].endswith('.mp4') for p in lm_batch['packets']), lm_batch)

    def test_delayed_audio_mpegts_slices_the_right_sound(self):
        # Delayed-audio MPEG-TS (-output_ts_offset 50, video 0..15, audio delayed +5s:
        # 3s tone [5..8], 3s silence [8..11], 4s tone [11..15]):
        # map_timeline finds silence at 8..11 (NOT 3..6), and audio_only slices carry the exact audio!
        a10 = self.root / 'a10.wav'
        ffmpeg(a10,
               *lavfi('sine=f=440:d=3'), *lavfi('anullsrc=r=16000:cl=mono:d=3'), *lavfi('sine=f=880:d=4'),
               '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]', '-map', '[a]')
        ts_da = self.root / 'delayed_aud.ts'
        ffmpeg(ts_da,
               *lavfi('color=c=gray:s=64x64:r=2:d=15'), '-itsoffset', '5.0', '-i', str(a10), '-map', '0:v:0',
               '-map', '1:a:0', *H264, '-c:a', 'aac', '-output_ts_offset', '50', '-f', 'mpegts')
        da_rep = map_timeline(ts_da, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(7.7 <= s['start'] <= 8.3 and 10.7 <= s['end'] <= 11.3 for s in da_rep['silent_breaks']), da_rep)
        self.assertTrue(any(p['start'] <= 5.2 and p['end'] >= 7.8 for p in da_rep['packets']), da_rep)
        da_batch = self.batch(ts_da, da_rep, 'da_out', workers=2)
        self.assertEqual(da_batch['status'], 'sliced_batch_ready', da_batch)

        # Direct audio_only slice of [5.5, 7.5] must have tone (~ -21 dB); [8.5, 10.5] must be silent (< -70 dB).
        for label, st, expect_silent in (('tone', 5.5, False), ('sil', 8.5, True)):
            sl = self.root / f'ts_{label}.wav'
            slice_media(ts_da, sl, start=st, duration=2.0, audio_only=True)
            vd = subprocess.run(
                ['ffmpeg', '-v', 'info', '-nostats', '-i', str(sl), '-af', 'volumedetect', '-f', 'null', '-'],
                capture_output=True, text=True, check=True, timeout=20,
            ).stderr
            mv = float(re.search(r'mean_volume:\s*([-+\d.]+)', vd).group(1))
            if expect_silent:
                self.assertLess(mv, -70.0, f'Expected silence at {st}s, got {mv} dB')
            else:
                self.assertGreater(mv, -35.0, f'Expected tone at {st}s, got {mv} dB')

    def test_delayed_matroska_terminal_silence_leaves_no_stub(self):
        # Terminal AAC silence in delayed MKV (tone 3..4, silence 4..8): no unsliceable millisecond EOF stub!
        a5_end_sil = self.root / 'a5_sil.wav'
        ffmpeg(a5_end_sil,
               *lavfi('sine=f=440:d=1'), *lavfi('anullsrc=r=16000:cl=mono:d=4'), '-filter_complex',
                '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]')
        mkv_term_sil = self.root / 'mkv_term_sil.mkv'
        ffmpeg(mkv_term_sil,
               *lavfi('color=c=black:s=64x64:r=2:d=8'), '-itsoffset', '3.0', '-i', str(a5_end_sil), '-map',
                '0:v:0', '-map', '1:a:0', *H264, '-c:a', 'aac')
        mt_rep = map_timeline(mkv_term_sil, min_silence=2.0, packet_duration=20, overlap=0)
        mt_batch = self.batch(mkv_term_sil, mt_rep, 'mkv_term_sil_out', workers=2)
        self.assertEqual(mt_batch['status'], 'sliced_batch_ready', mt_batch)

    def test_positive_start_matroska_rebases_duration(self):
        # Positive-start video-only MKV (-output_ts_offset 5, 2s): duration rebases to ~2s (NOT 7s), slices cleanly!
        pos_mkv = self.root / 'pos_start.mkv'
        ffmpeg(pos_mkv, *lavfi('color=c=red:s=64x64:r=2:d=2'), *H264, '-output_ts_offset', '5')
        pos_rep = map_timeline(pos_mkv, packet_duration=10, overlap=0)
        self.assertAlmostEqual(pos_rep['duration_seconds'], 2.0, delta=0.2)
        pos_batch = self.batch(pos_mkv, pos_rep, 'pos_out', workers=1)
        self.assertEqual(pos_batch['status'], 'sliced_batch_ready', pos_batch)

    def test_mpegts_slice_keeps_late_audio_in_sync(self):
        # Native MPEG-TS slicing preserves A/V sync when audio starts +4s late (does NOT shift audio to t=0).
        a6 = self.root / 'a6.wav'
        ffmpeg(a6,
               *lavfi('sine=f=440:d=3'), *lavfi('anullsrc=r=16000:cl=mono:d=3'), '-filter_complex',
                '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]')
        ts_sync = self.root / 'ts_sync.ts'
        ffmpeg(ts_sync,
               *lavfi('testsrc2=size=96x64:rate=10:duration=10'), '-itsoffset', '4.0', '-i', str(a6), '-map',
                '0:v:0', '-map', '1:a:0', *H264, '-c:a', 'aac', '-output_ts_offset', '50', '-f', 'mpegts')
        sync_out = self.root / 'ts_sync_out.mp4'
        slice_media(ts_sync, sync_out, start=0.0, duration=10.0)
        sync_probe = probe_media(sync_out)
        a_stream = next(s for s in sync_probe['streams'] if s['codec_type'] == 'audio')
        self.assertGreaterEqual(float(a_stream['start_time']), 3.7, sync_probe)

    def test_low_fps_tail_slice_with_explicit_fps(self):
        # Low-fps 1fps MPEG-TS tail slice [4.5, 4.9] succeeds EVEN WITH explicit --fps 2!
        ts_1fps = self.root / '1fps.ts'
        ffmpeg(ts_1fps,
               *lavfi('testsrc2=size=96x64:rate=1:duration=5'), *lavfi('sine=f=440:d=5'), *H264, '-c:a', 'aac',
               '-f', 'mpegts')
        fps2_out = self.root / '1fps_tail.mp4'
        fps2_res = slice_media(ts_1fps, fps2_out, start=4.5, duration=0.4, fps=2.0)
        self.assertIsNotNone(fps2_res['video'], fps2_res)

    def test_early_ending_and_late_silent_audio(self):
        # Early-ending AAC MKV (10s video, 5s audio = 1s tone + 4s silence) AND delayed-silent TS both batch-slice cleanly!
        a5_end_sil = self.root / 'a5_sil.wav'
        ffmpeg(a5_end_sil,
               *lavfi('sine=f=440:d=1'), *lavfi('anullsrc=r=16000:cl=mono:d=4'), '-filter_complex',
                '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]')
        early_mkv = self.root / 'early_aac.mkv'
        ffmpeg(early_mkv,
               *lavfi('color=c=black:s=64x64:r=2:d=10'), '-i', str(a5_end_sil), '-map', '0:v:0', '-map', '1:a:0',
               *H264, '-c:a', 'aac')
        em_rep = map_timeline(early_mkv, min_silence=2.0, packet_duration=20, overlap=0)
        em_batch = self.batch(early_mkv, em_rep, 'early_aac_out', workers=2, audio_ext='.m4a')
        self.assertEqual(em_batch['status'], 'sliced_batch_ready', em_batch)

        # Delayed-audio MPEG-TS with leading silence (3s delay, 4s silence + 2s tone): zero 2us stub!
        a_lead = self.root / 'lead_sil.wav'
        ffmpeg(a_lead,
               *lavfi('anullsrc=r=16000:cl=mono:d=4'), *lavfi('sine=f=440:d=2'), '-filter_complex',
                '[0:a][1:a]concat=n=2:v=0:a=1[a]', '-map', '[a]')
        ts_lead = self.root / 'ts_lead_sil.ts'
        ffmpeg(ts_lead,
               *lavfi('color=c=black:s=64x64:r=2:d=9'), '-itsoffset', '3.0', '-i', str(a_lead), '-map', '0:v:0',
               '-map', '1:a:0', *H264, '-c:a', 'aac', '-f', 'mpegts')
        tl_rep = map_timeline(ts_lead, min_silence=2.0, packet_duration=20, overlap=0)
        tl_batch = self.batch(ts_lead, tl_rep, 'ts_lead_out', workers=2, audio_ext='.m4a')
        self.assertEqual(tl_batch['status'], 'sliced_batch_ready', tl_batch)

    def test_closing_slide_survives_mapping_and_batching(self):
        # Documented map_timeline -> slice_batch(--with-keyframes) preserves 0.52s closing blue slide with exact ~4.08s onset,
        # AND silent closing blue slide is preserved (not marked silence_and_frozen_visuals)!
        close_av = self.root / 'close_av.mp4'
        ffmpeg(close_av,
               *lavfi('color=c=red:s=64x64:r=25:d=4.08'), *lavfi('color=c=blue:s=64x64:r=25:d=0.52'),
               *lavfi('sine=f=440:d=4.60'), '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]',
               '-map', '2:a:0', *H264, '-c:a', 'aac')
        ca_rep = map_timeline(close_av, packet_duration=20, overlap=0)
        self.assertTrue(any(abs(t - 4.08) <= 0.1 for t in ca_rep['scene_changes']), ca_rep)
        ca_batch = self.batch(close_av, ca_rep, 'close_av_out', workers=1, with_keyframes=True)
        self.assertEqual(ca_batch['status'], 'sliced_batch_ready', ca_batch)
        kf = ca_batch['packets'][0]['keyframes']
        self.assertEqual(kf['frame_count'], 2, kf)
        self.assertAlmostEqual(kf['slide_timeline'][1]['start_local_seconds'], 4.08, delta=0.1)

        close_sil = self.root / 'close_sil.mp4'
        ffmpeg(close_sil,
               *lavfi('color=c=red:s=64x64:r=25:d=4.08'), *lavfi('color=c=blue:s=64x64:r=25:d=0.52'),
               *lavfi('sine=f=440:d=1.0'), *lavfi('anullsrc=r=16000:cl=mono:d=3.60'), '-filter_complex',
                '[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a]concat=n=2:v=0:a=1[a]', '-map', '[v]', '-map', '[a]',
               *H264, '-c:a', 'aac')
        cs_rep = map_timeline(close_sil, min_silence=2.0, packet_duration=20, overlap=0)
        self.assertTrue(any(p['mode'] == 'native_video' and p['end'] >= 4.5 for p in cs_rep['packets']), cs_rep)

    def test_batch_slices_mapper_packets_and_keeps_source_origin(self):
        manifest = self.root / 'batch manifest.json'
        data = map_timeline(self.media, packet_duration=6, overlap=.5, skip_scene=True)
        manifest.write_text(json.dumps(data), encoding='utf-8')
        # Mode-aware default emits .m4a (4-5x smaller than .wav) for audio_plus_keyframes packets.
        auto_out = self.root / 'auto batch'
        auto_receipt = self.root / 'auto receipt.json'
        auto_res = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                       auto_out, '--workers', 2, '--overlap', 1, '--receipt', auto_receipt, '--source-origin', 100)
        self.assertEqual(auto_res.returncode, 0, auto_res.stdout + auto_res.stderr)
        auto_report = json.loads(auto_receipt.read_text(encoding='utf-8'))
        self.assertEqual(auto_report['status'], 'sliced_batch_ready')
        self.assertTrue((auto_out / 'packet-001.m4a').exists())
        self.assertEqual(auto_report['packets'][0]['recommended_mode'], 'audio_plus_keyframes')

        # Explicit --audio-ext .wav override continues to work cleanly.
        wav_out = self.root / 'wav batch'
        wav_res = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                      wav_out, '--workers', 2, '--audio-ext', '.wav')
        self.assertEqual(wav_res.returncode, 0, wav_res.stdout + wav_res.stderr)
        self.assertTrue((wav_out / 'packet-001.wav').exists())

        # --force-video encodes all packets as .mp4.
        output = self.root / 'video batch'
        receipt = self.root / 'batch receipt.json'
        result = cli('slice_clip.py', self.media, '--batch-manifest', manifest, '--output-dir',
                     output, '--workers', 2, '--overlap', 1, '--receipt', receipt, '--source-origin', 100,
                     '--force-video')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(receipt.read_text(encoding='utf-8'))
        self.assertEqual(report['status'], 'sliced_batch_ready')
        packets = report['packets']
        self.assertEqual(len(packets), 3)
        self.assertEqual(packets[1]['requested_start_seconds'], 5)
        self.assertEqual(packets[2]['requested_start_seconds'], data['packets'][2]['start'])
        for index, packet in enumerate(packets, 1):
            path = output / f'packet-{index:03d}.mp4'
            self.assertEqual(packet['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(packet['recommended_mode'], 'audio_plus_keyframes')
            self.assertEqual(packet['source_origin_seconds'], 100 + packet['requested_start_seconds'])
            self.assertIn('decoded trimming', packet['timing_note'])
            self.assertNotIn('approximate', packet['timestamp_mapping'])
        retry = cli('slice_clip.py', self.media, '--manifest', manifest, '--output-dir', output, '--force-video')
        self.assertEqual(retry.returncode, 1)
        self.assertIn('Existing packet is protected', retry.stderr)

    def test_audio_batch_passes_the_source_ready_cli(self):
        manifest = self.root / 'audio manifest.json'
        manifest.write_text(json.dumps({'packets': [{'start': 1, 'end': 3}]}), encoding='utf-8')
        output = self.root / 'audio batch'
        result = cli('slice_clip.py', self.media, '--manifest', manifest, '--output-dir',
                     output, '--audio-only')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        path = output / 'packet-001.m4a'
        self.assertTrue(path.exists())
        result = cli('source_ready.py', path, '--audio-only', '--duration', 2,
                     '--receipt', output / 'ready.json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertAlmostEqual(report['decoded_end_seconds']['audio'], 2.0, delta=0.1)
        self.assertEqual(report['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_unified_default_packet_byte_cap_below_24mib(self):
        self.assertEqual(media_common.DEFAULT_PACKET_MAX_BYTES, 23_000_000)
        self.assertLess(media_common.DEFAULT_PACKET_MAX_BYTES, 24 * 1024 * 1024)
        self.assertEqual(inspect.signature(slice_clip.slice_media).parameters['max_bytes'].default,
                         media_common.DEFAULT_PACKET_MAX_BYTES)
        self.assertEqual(inspect.signature(source_ready.check).parameters['max_bytes'].default,
                         media_common.DEFAULT_PACKET_MAX_BYTES)
        self.assertEqual(inspect.signature(slice_clip.slice_batch).parameters['audio_ext'].default, '.m4a')

    def test_two_stage_video_seek_reencodes_from_requested_frame(self):
        path = self.root / 'late seek.mp4'
        result = cli('slice_clip.py', self.media, '--start', 8, '--duration', 1, '--output', path)
        self.assertEqual(result.returncode, 0, result.stderr)
        first_frame = subprocess.run(
            ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-frames:v', '1',
             '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-'],
            capture_output=True, check=True, timeout=20,
        )
        self.assertAlmostEqual(first_frame.stdout[0], 30, delta=5)


class RequestedFrameTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.media=self.root/'fixture.mp4'
        ffmpeg(self.media, *lavfi('testsrc2=size=96x64:rate=10'), '-t', '1', *H264)
        self.digest=hashlib.sha256(self.media.read_bytes()).hexdigest()

    def test_source_identity_mapping_and_candidate_only_receipt(self):
        result=capture(self.media,self.root/'frames',[0,.5],'fixture states',source_origin=12)
        self.assertEqual(result['status'],'captured_candidates_not_reviewed')
        self.assertEqual(len(result['frames']),2)
        self.assertEqual(result['frames'][1]['requested_source_seconds'],12.5)
        self.assertIsNone(result['frames'][1]['actual_source_seconds'])
        self.assertFalse(result['semantic_coverage_verified'])
        self.assertTrue(result['source_size_mtime_unchanged'])
        self.assertEqual(self.digest,hashlib.sha256(self.media.read_bytes()).hexdigest())
        self.assertEqual(json.loads((self.root/'frames/capture.json').read_text())['status'],result['status'])

    def test_eof_and_storage_failure_never_issue_success(self):
        for name,times,budget in [('eof',[9],1_000_000),('tiny',[0],1)]:
            result=capture(self.media,self.root/name,times,'boundary',max_bytes=budget)
            self.assertEqual(result['status'],'blocked')
            self.assertFalse(result['semantic_coverage_verified'])

    def test_invalid_or_existing_batch_is_not_reset(self):
        for times in ([float('nan')],[-1],[0,0],list(range(13))):
            with self.assertRaises(ValueError): capture(self.media,self.root/'invalid',times,'fixture')
        folder=self.root/'existing'
        folder.mkdir()
        (folder/'capture.json').write_text('preserve')
        with self.assertRaises(FileExistsError): capture(self.media,folder,[0],'fixture')
        self.assertEqual((folder/'capture.json').read_text(),'preserve')

    def test_local_reference_input_is_rejected(self):
        playlist = self.root / 'reference.m3u8'
        ffmpeg(playlist, '-i', str(self.media), '-c', 'copy', '-f', 'hls')
        result = capture(playlist, self.root/'reference-frames', [0], 'reference negative')
        self.assertEqual(result['status'], 'blocked')


class FrameSheetTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.output = self.root / 'sheet.png'

    def video(self, *args):
        source = self.root / 'fixture.mp4'
        ffmpeg(source,
               *lavfi('color=black:size=320x180:rate=20:duration=3'), '-c:v', 'libx264', '-fps_mode',
                'passthrough', *args)
        return source

    def test_flash_and_return_are_visible_in_cropped_preview(self):
        source = self.video('-vf', "drawbox=x=160:y=50:w=70:h=45:c=white:t=fill:enable='eq(n,31)'")
        digest = hashlib.sha256(source.read_bytes()).digest()
        times, count, size = make_sheet(source, self.output, crop=(160, 50, 70, 45),
                                        size=140, tiles=3)
        self.assertEqual(times, [0, 1.55, 2.95])
        self.assertEqual(count, 60)
        with Image.open(self.output) as sheet:
            self.assertEqual(size, sheet.size)
            self.assertGreater(sheet.getpixel((210, 45))[0], 225)
        self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), digest)

    def test_native_frames_preserve_irregular_pts_and_clip_origin(self):
        source = self.video('-vf', "select='not(eq(n,22))'")
        times, count, _ = make_sheet(source, self.output, start=1, end=1.2, source_origin=3600,
                                     every_frame=True)
        self.assertEqual(count, 3)
        self.assertEqual(times, [3601, 3601.05, 3601.15])
        self.assertEqual(stamp(times[1]), '01:00:01.050')

    def test_paired_regions_keep_same_frame_even_with_odd_sizes(self):
        source = self.video('-vf', "drawbox=x=0:y=0:w=80:h=40:c=white:t=fill:enable='eq(n,2)',"
                            "drawbox=x=240:y=140:w=80:h=40:c=white:t=fill:enable='eq(n,3)'")
        times, _, _ = make_sheet(source, self.output, start=0.1, end=0.2, every_frame=True,
                                 crop=(0, 0, 69, 31), pair=(240, 140, 65, 27), size=140)
        self.assertEqual(times, [0.1, 0.15])
        with Image.open(self.output) as sheet:
            self.assertEqual(sheet.size, (140, 102))
            for y, expected in [(12, [True, False]), (63, [False, True])]:
                self.assertEqual([sheet.getpixel((x, y))[0] > 128 for x in (25, 100)], expected)

    def test_nonzero_transport_clock(self):
        source = self.video('-f', 'mpegts', '-output_ts_offset', '52')
        times, _, _ = make_sheet(source, self.output, start=2.1, end=2.3, every_frame=True)
        self.assertEqual(times, [2.1, 2.15, 2.2, 2.25])

    def test_rotated_crop_uses_display_coordinates(self):
        source = self.video()
        # FFmpeg silently clamps an out-of-bounds origin unless checked against rotated dimensions.
        probe = {'streams': [dict(codec_type='video', duration=3, width=320, height=180,
                                  side_data_list=[dict(rotation=-90)])]}
        with patch('media_common.probe_media', return_value=probe):
            with self.assertRaisesRegex(ValueError, 'Crop must fit'):
                make_sheet(source, self.output, crop=(200, 20, 50, 50))

    def test_delayed_video_does_not_shift_to_audio_start(self):
        source = self.root / 'late.mp4'
        ffmpeg(source,
               *lavfi('testsrc2=s=128x80:r=10:d=1'), *lavfi('sine=duration=3'), '-vf', 'setpts=PTS+1/TB',
               '-fps_mode', 'passthrough', '-c:v', 'libx264')
        times, _, _ = make_sheet(source, self.output, start=0.5, end=1.2, every_frame=True)
        self.assertEqual(times, [1, 1.1])

    def test_exact_mode_fails_closed_and_cleans_work(self):
        source = self.video()
        for kwargs in [dict(tiles=4, every_frame=True), dict(crop=(250, 0, 140, 20)),
                       dict(pair=(0, 0, 10, 10)), dict(crop=(0, 0, 10, 10), pair=(310, 0, 30, 10)),
                       dict(end=float('nan')), dict(start=4), dict(tiles=49),
                       dict(every_frame=True, tiles=12, size=960, end=0.6)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                make_sheet(source, self.output, **kwargs)
            self.assertEqual(list(self.root.iterdir()), [source])

    def test_existing_paths_and_source_are_protected(self):
        source = self.video()
        self.output.write_text('keep', encoding='utf-8')
        for target in (self.output, source):
            with self.assertRaises(FileExistsError):
                make_sheet(source, target)
        self.assertEqual(self.output.read_text(encoding='utf-8'), 'keep')

    def test_cli_prints_source_resolution_and_mode_specific_budget_error(self):
        source = self.video()
        proc = subprocess.run([
            sys.executable, str(SCRIPTS / 'frame_sheet.py'),
            str(source), '--start', '0', '--end', '1', '--tiles', '3', '--output', str(self.output),
        ], check=True, capture_output=True, text=True, encoding='utf-8')
        self.assertIn('source 320x180 | sheet ', proc.stdout)

        over = subprocess.run([
            sys.executable, str(SCRIPTS / 'frame_sheet.py'),
            str(source), '--start', '0', '--end', '1', '--tiles', '4', '--every-frame',
           '--output', str(self.root / 'over.png'),
        ], capture_output=True, text=True, encoding='utf-8')
        self.assertNotEqual(over.returncode, 0)
        self.assertIn('raise --tiles', over.stderr)


class ScoutAndClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.media = cls.root / 'sample.mp4'
        ffmpeg(cls.media,
               *lavfi('testsrc2=size=320x180:rate=10:duration=6'), *lavfi('sine=frequency=440:duration=6'), *H264,
               '-c:a', 'aac')
        cls.digest = hashlib.sha256(cls.media.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_scout_generates_timestamped_sheet_without_touching_source(self):
        out = self.root / 'sheet.jpg'
        result = scout(self.media, out, count=6, cols=3, tile_width=160, source_origin=60)
        self.assertEqual(result['status'], 'scout_sheet_ready')
        self.assertEqual(result['tile_count'], 6)
        self.assertTrue(result['source_size_mtime_unchanged'])
        self.assertTrue(result['sampled_source_stamps'][0].startswith('01:'))
        with Image.open(out) as im:
            self.assertEqual(im.width, 3 * 160)
            self.assertEqual(im.height, 2 * 90)
        self.assertEqual(self.digest, hashlib.sha256(self.media.read_bytes()).hexdigest())

    def test_scout_protects_existing_output_and_rejects_playlists(self):
        existing = self.root / 'existing.jpg'
        existing.write_text('keep')
        with self.assertRaises(FileExistsError):
            scout(self.media, existing, count=2)
        self.assertEqual(existing.read_text(), 'keep')

        playlist = self.root / 'ref.m3u8'
        ffmpeg(playlist, '-i', str(self.media), '-c', 'copy', '-f', 'hls')
        with self.assertRaises(subprocess.SubprocessError):
            scout(playlist, self.root / 'ref-sheet.jpg', count=2)

    def test_slice_native_video_and_audio_only(self):
        clip = self.root / 'clip.mp4'
        res = slice_media(self.media, clip, start=1.0, duration=3.0, height=180, source_origin=120.0, fps=2.0, mono=True)
        self.assertEqual(res['status'], 'sliced_packet_ready')
        self.assertEqual(res['mode'], 'native_video')
        self.assertEqual(res['source_origin_seconds'], 121.0)
        self.assertTrue(res['audio_present'])
        self.assertEqual(res['video']['height'], 180)
        self.assertTrue(2.5 <= res['actual_duration_seconds'] <= 3.5)

        audio = self.root / 'clip.wav'
        ares = slice_media(self.media, audio, start=0.5, duration=2.0, audio_only=True)
        self.assertEqual(ares['mode'], 'audio_only')
        self.assertIsNone(ares['video'])
        self.assertTrue(ares['audio_present'])
        self.assertEqual(self.digest, hashlib.sha256(self.media.read_bytes()).hexdigest())

    def test_slice_enforces_duration_and_budget_bounds(self):
        with self.assertRaises(ValueError):
            slice_media(self.media, self.root / 'too-long.mp4', start=0, duration=601)
        with self.assertRaises(ValueError):
            slice_media(self.media, self.root / 'too-small-budget.mp4', start=0, duration=2, max_bytes=100)
        self.assertFalse((self.root / 'too-small-budget.mp4').exists())

    def test_scout_manifest_collision_leaves_no_orphan_and_handles_audio_tail(self):
        # Existing manifest must fail before creating the contact-sheet image.
        orphan_img = self.root / 'should-not-exist.jpg'
        existing_manifest = self.root / 'existing-manifest.json'
        existing_manifest.write_text('{"keep":true}', encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, '-B', str(SCRIPTS / 'scout_video.py'),
             str(self.media), '--output', str(orphan_img), '--manifest', str(existing_manifest)],
            capture_output=True, text=True, encoding='utf-8', timeout=40,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(orphan_img.exists())
        self.assertEqual(existing_manifest.read_text(encoding='utf-8'), '{"keep":true}')

        # Audio extending past the final video frame must not fail scouting.
        tail = self.root / 'audio-tail.mkv'
        ffmpeg(tail,
               *lavfi('testsrc2=size=160x90:rate=10:duration=1.2'), *lavfi('sine=duration=4.0'), '-metadata',
                'title=हिंदी — Scout', '-c:v', 'libx264', '-c:a', 'pcm_s16le')
        out_tail = self.root / 'tail-sheet.jpg'
        res = scout(tail, out_tail, count=4, cols=2, tile_width=160)
        self.assertEqual(res['status'], 'scout_sheet_ready')
        self.assertEqual(res['tile_count'], 4)
        self.assertLessEqual(res['source_duration_seconds'], 1.3)

        # Late-starting video [5, 7] inside 7s container accepts --start 5.2 and defaults cleanly to [5, 7].
        late_vid = self.root / 'late-video.mp4'
        ffmpeg(late_vid,
               '-itsoffset', '5.0', *lavfi('testsrc2=size=160x90:rate=10:duration=2.0'),
               *lavfi('sine=duration=7.0'), '-map', '0:v:0', '-map', '1:a:0', *H264, '-c:a', 'aac')
        res_default = scout(late_vid, self.root / 'late-default.jpg', count=4, cols=2, tile_width=160)
        self.assertEqual(res_default['status'], 'scout_sheet_ready')
        self.assertGreaterEqual(res_default['window_seconds'][0], 4.9)
        self.assertGreaterEqual(res_default['window_seconds'][1], 6.8)
        res_sub = scout(late_vid, self.root / 'late-sub.jpg', start=5.2, count=3, cols=3, tile_width=160)
        self.assertEqual(res_sub['status'], 'scout_sheet_ready')
        self.assertEqual(res_sub['tile_count'], 3)
        self.assertGreaterEqual(res_sub['sampled_local_seconds'][0], 5.2)

        # Delayed-video MPEG-TS extracts every tile on the container clock with 0 missing tiles.
        late_ts = self.root / 'late-video.ts'
        ffmpeg(late_ts,
               '-itsoffset', '3.0', *lavfi('testsrc2=size=160x90:rate=10:duration=4.0'),
               *lavfi('sine=duration=7.0'), '-map', '0:v:0', '-map', '1:a:0', *H264, '-c:a', 'aac',
               '-output_ts_offset', '50', '-f', 'mpegts')
        res_ts = scout(late_ts, self.root / 'late-ts.jpg', count=4, cols=2, tile_width=160)
        self.assertEqual(res_ts['status'], 'scout_sheet_ready')
        self.assertEqual(res_ts['tile_count'], 4)
        self.assertEqual(res_ts['missing_local_seconds'], [])

        # 1fps MPEG-TS retains held final frames near EOF (no missing tiles on --count 12).
        ts_1fps = self.root / 'one-fps.ts'
        ffmpeg(ts_1fps,
               *lavfi('testsrc2=size=160x90:rate=1:duration=5.0'), *lavfi('sine=duration=5.0'), *H264, '-c:a',
                'aac', '-f', 'mpegts')
        res_1fps = scout(ts_1fps, self.root / 'one-fps.jpg', count=12, cols=4, tile_width=160)
        self.assertEqual(res_1fps['status'], 'scout_sheet_ready')
        self.assertEqual(res_1fps['tile_count'], 12)
        self.assertEqual(res_1fps['missing_local_seconds'], [])


class SourceReadyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.good = cls.root / 'good.mp4'
        ffmpeg(cls.good, *lavfi('testsrc2=size=320x180:rate=10'), '-t', '2', '-c:v', 'libx264')
        cls.audio = cls.root / 'tone.wav'
        ffmpeg(cls.audio, *lavfi('sine=duration=2'))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def gate(self, media, duration='2', extra=()):
        receipt = self.root / 'receipt.json'
        receipt.write_text('{"status":"media_ready_not_semantically_reviewed"}', encoding='utf-8')
        p = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'source_ready.py'), str(media), '--duration', duration, '--receipt', str(receipt), *extra], capture_output=True, text=True, timeout=40)
        return p.returncode, json.loads(receipt.read_text(encoding='utf-8'))

    def test_valid_silent_source(self):
        code, result = self.gate(self.good)
        self.assertEqual(code, 0)
        self.assertTrue(result['full_decode_passed'])
        self.assertFalse(result['audio_present'])

    def test_missing_source_invalidates_old_pass(self):
        code, result = self.gate(self.root / 'missing.mp4')
        self.assertNotEqual(code, 0)
        self.assertEqual(result['status'], 'blocked')

    def test_caption_file_is_not_video(self):
        path = self.root / 'captions.json'
        path.write_text('{"events":[]}', encoding='utf-8')
        self.assertNotEqual(self.gate(path)[0], 0)

    def test_truncated_media(self):
        path = self.root / 'truncated.mp4'
        path.write_bytes(self.good.read_bytes()[:200])
        self.assertNotEqual(self.gate(path)[0], 0)

    def test_wrong_duration(self):
        self.assertNotEqual(self.gate(self.good, '20')[0], 0)

    def test_required_audio_missing(self):
        self.assertNotEqual(self.gate(self.good, extra=['--require-audio'])[0], 0)

    def test_audio_only_gate_checks_duration_decode_digest_and_invariance(self):
        before = self.audio.stat()
        digest = hashlib.sha256(self.audio.read_bytes()).hexdigest()
        code, result = self.gate(self.audio, extra=['--audio-only'])
        self.assertEqual(code, 0, result)
        self.assertTrue(result['audio_present'])
        self.assertTrue(result['full_decode_passed'])
        self.assertEqual(result['decoded_end_seconds'], {'audio': 2})
        self.assertIsNone(result['video'])
        self.assertEqual(result['decoded_frames'], 0)
        self.assertEqual(result['sha256'], digest)
        after = self.audio.stat()
        self.assertEqual((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))
        self.assertNotEqual(self.gate(self.audio)[0], 0)
        self.assertNotEqual(self.gate(self.audio, '4', extra=['--audio-only'])[0], 0)
        self.assertNotEqual(self.gate(self.good, extra=['--audio-only'])[0], 0)

    def test_audio_only_rejects_truncated_and_reference_inputs(self):
        truncated = self.root / 'truncated.wav'
        truncated.write_bytes(self.audio.read_bytes()[:4000])
        disguised = self.root / 'reference.wav'
        disguised.write_text(f"ffconcat version 1.0\nfile '{self.audio.name}'\n", encoding='utf-8')
        for path in (truncated, disguised):
            with self.subTest(path=path.name):
                code, result = self.gate(path, extra=['--audio-only'])
                self.assertNotEqual(code, 0)
                self.assertEqual(result['status'], 'blocked')

    def test_insufficient_resolution(self):
        self.assertNotEqual(self.gate(self.good, extra=['--min-height', '1080'])[0], 0)

    def test_nonfinite_duration(self):
        self.assertNotEqual(self.gate(self.good, 'nan')[0], 0)

    def test_each_required_stream_must_cover_interval(self):
        for video_duration, audio_duration in ((1, 2), (2, 1), (2, 2)):
            with self.subTest(video=video_duration, audio=audio_duration):
                path = self.root / f'streams-{video_duration}-{audio_duration}.mkv'
                ffmpeg(path,
                       *lavfi(f'testsrc2=size=96x64:rate=10:duration={video_duration}'),
                       *lavfi(f'sine=duration={audio_duration}'), '-c:v', 'libx264', '-c:a', 'pcm_s16le')
                code, _ = self.gate(path, extra=['--require-audio'])
                self.assertEqual(code == 0, video_duration == audio_duration == 2)

    def test_playlists_rejected_even_when_local_media_is_valid(self):
        playlist = self.root / 'reference.m3u8'
        ffmpeg(playlist, '-i', str(self.good), '-c', 'copy', '-f', 'hls')
        # Content detection, not a filename extension check.
        disguised = self.root / 'playlist.mp4'
        disguised.write_bytes(playlist.read_bytes())
        for path in (playlist, disguised):
            with self.subTest(path=path.name): self.assertNotEqual(self.gate(path)[0], 0)

    def test_receipt_alias_cannot_modify_media(self):
        for kind in ('hardlink', 'symlink'):
            with self.subTest(kind=kind):
                source = self.root / f'alias-source-{kind}.mp4'
                source.write_bytes(self.good.read_bytes())
                before = source.read_bytes()
                receipt = self.root / f'alias-{kind}.json'
                try:
                    if kind == 'hardlink': receipt.hardlink_to(source)
                    else: receipt.symlink_to(source)
                except OSError as exc:
                    if kind == 'symlink': continue  # Windows may disallow symlinks.
                    raise exc
                p = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'source_ready.py'), str(source), '--duration', '2',
                                   '--receipt', str(receipt)], capture_output=True, text=True, timeout=40)
                self.assertNotEqual(p.returncode, 0)
                self.assertEqual(source.read_bytes(), before)

    def test_low_fps_packets_and_non_ascii_metadata_pass(self):
        # Reproduce --fps 2 fractional duration (5.7s) and --fps 0.5 (6.0s) plus non-ASCII tags under cp1252.
        low2 = self.root / 'fps2.mp4'
        ffmpeg(low2,
               *lavfi('testsrc2=size=160x90:rate=2:duration=5.7'), '-metadata', 'title=मनोविज्ञान — Lecture 日本語',
               *H264)
        receipt = self.root / 'low2.json'
        proc = subprocess.run(
            [sys.executable, '-B', '-X', 'utf8=0', str(SCRIPTS / 'source_ready.py'), str(low2), '--duration', '5.7', '--receipt', str(receipt)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=40,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(receipt.read_text(encoding='utf-8'))['status'], 'media_ready_not_semantically_reviewed')

        low_half = self.root / 'fps05.mp4'
        ffmpeg(low_half, *lavfi('testsrc2=size=160x90:rate=0.5:duration=6'), *H264)
        code, result = self.gate(low_half, '6.0')
        self.assertEqual(code, 0, result)

    def test_late_starting_stream_is_rejected(self):
        late = self.root / 'late-video.mkv'
        ffmpeg(late,
               '-itsoffset', '1.0', *lavfi('testsrc2=size=96x64:rate=10:duration=2'), *lavfi('sine=duration=3'),
               '-c:v', 'libx264', '-c:a', 'pcm_s16le')
        code, result = self.gate(late, '3', extra=['--require-audio'])
        self.assertNotEqual(code, 0)
        self.assertEqual(result['status'], 'blocked')

    def test_positive_start_matroska_rebases_cleanly(self):
        pos_mkv = self.root / 'pos-start.mkv'
        ffmpeg(pos_mkv, *lavfi('testsrc2=size=160x90:rate=10:duration=2'), *H264, '-output_ts_offset', '5')
        code, result = self.gate(pos_mkv, '2')
        self.assertEqual(code, 0, result)
        self.assertTrue(result['full_decode_passed'])


if __name__ == '__main__':
    unittest.main()
