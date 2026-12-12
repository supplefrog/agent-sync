# Audio Foley Slice Catalog & Acoustic Pre-Flight

## 1. Slice-Level Ear Verification (`recordings/manifest.json`)
File names and Freesound tags are frequently wrong (e.g., sharp scrapes or crunchy impacts labeled as soft or wet textures).
- Audit raw recordings by ear and record verified descriptions AND slice-level behavior (onset times, character, usable frequency band) in `work/recordings/manifest.json`.
- Purge or blacklist mislabeled files immediately so future edits never pull them back in.

## 2. Deterministic `< 0.5 s` Acoustic Pre-Flight Gate
Before rendering/muxing video, run a pure-Python/NumPy acoustic check on every placed stem and master mix:
1. **Peak-normalize sparse transients (NEVER RMS-normalize quiet slices):** RMS-normalizing a quiet low-crest slice (`8–12 dB` crest) boosts background room tone by `+25 dB`, creating audible noise swells. Require high crest factor (`crest_factor_db >= 18 dB`) on sparse transient slices and normalize by **peak** (`-14..-10 dBFS`), capping applied gain at `<= +14 dB`.
2. **Match spectral character to surface material:** Check spectral centroid and high-frequency energy against the target material (e.g., low-pass dull/soft/organic contacts rather than leaving sharp high-frequency drip or metallic ringing).
3. **Sync & zero abrupt cutoffs:** Align contact transients directly to live physical velocity/contact peaks from scene metrics (`onset_lag <= 1 frame`), assert `abrupt_cutoff_count == 0` (fade-in/out every slice cleanly), and enforce `peak_dbfs <= -1.0` (`0` digital clips).
4. **3-second isolated stem audition:** Render a `< 0.2 s` isolated stem + mix `.wav` snippet for the affected beat and ear-verify it BEFORE spending minutes rendering or muxing video.
