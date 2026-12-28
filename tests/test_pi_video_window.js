'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { allowance, readWindow } = require('../tools/pi/video/window.js');

const text = text => ({ type: 'text', text });
const head = fields => text(JSON.stringify(fields));
const image = { type: 'image', mimeType: 'image/png', data: 'AQID' };
const audio = { type: 'audio', mimeType: 'audio/wav', data: 'BAU=' };
const frame = n => [text(`Frame at ${n} seconds.`), image];
const clip = (a, b) => [text(`Audio [${a}s, ${b}s]`), audio];
const options = { end: 4, fps: 1, modalities: ['frames', 'audio'] };
async function batch(pages, args, budget = allowance()) {
  const result = await readWindow(async () => pages.shift(), 'alias', { ...options, ...args }, budget);
  return JSON.parse(result.content[0].text.split('\n')[0]);
}

test('bounded requests follow more than 32 cursors, preserving all request options', async () => {
  const request = { end: 40, fps: 1, resolution: 222, modalities: ['frames'] };
  let n = 0;
  const result = await readWindow(async params => {
    assert.deepEqual(params, { ...request, start: undefined, cursor: n === 0 ? undefined : `c-${n}` });
    const time = n++;
    return [head({ next_cursor: n < 40 ? `c-${n}` : null }), ...frame(time)];
  }, 'alias', request, allowance());
  assert.equal(n, 40);
  assert.equal(result.details.blocks.length, 81);
  assert.equal(JSON.parse(result.details.blocks[0].text).coverage.partial, false);
});

test('source cadence preserves the precise hosted fraction and probes without a continuation', async () => {
  const fps = 30000 / 1001;
  const requests = [];
  const request = { ...options, cursor: 'continue', fps: 'source' };
  await readWindow(async args => {
    requests.push(args);
    return [head({ source_fps: fps })];
  }, 'alias', request, allowance());
  assert.deepEqual(requests, [{ modalities: [] }, { ...request, start: undefined, resolution: undefined, fps }]);
});

test('manual, unbounded, byte and time stops retain exactly the first undelivered cursor', async t => {
  const cursor = 'opaque:ab+/=';
  const first = [head({ next_cursor: cursor, audio_status: 'pending' }), ...frame(0)];
  const second = [head({ next_cursor: 'next' }), ...frame(1), ...clip(0, 4)];
  for (const [args, budget, reason] of [
    [{ auto_page: false }, undefined, 'single_page'], [{ end: undefined }, undefined, 'single_page'],
    [{}, { ...allowance(), bytes: 1700 }, 'byte_budget'], [{}, undefined, 'time_budget'],
  ]) {
    if (reason === 'time_budget') {
      let now = 0;
      t.mock.method(performance, 'now', () => now += 61000);
    }
    const pages = [first, second];
    const meta = await batch(pages, args, budget);
    assert.equal(pages.length, reason === 'byte_budget' ? 0 : 1);
    assert.equal(meta.next_cursor, cursor);
    assert.equal(meta.coverage.stop, reason);
    assert.equal(meta.coverage.partial, true);
    assert.equal(meta.coverage.audio.status, 'pending');
    assert.equal(meta.coverage.frames.count, 1);
  }
});

test('a clipped window, missed grid sample and disjoint sound are explicit gaps, not complete evidence', async () => {
  const blocks = [head({ window_seconds: [1, 4], timestamp_basis: 'research_fps_grid' }),
    ...frame(1), ...clip(1, 2), ...frame(3), ...clip(3, 4)];
  const { coverage } = await batch([blocks], { end: 5 });
  assert.equal(coverage.partial, true);
  assert.deepEqual(coverage.requested_window_seconds, [0, 5]);
  assert.deepEqual(coverage.uncovered_seconds, [[0, 1], [4, 5]]);
  assert.equal(coverage.frames.status, 'partial');
  assert.equal(coverage.frames.max_gap_seconds, 2);
  assert.equal(coverage.frames.grid_gaps, 3);
  assert.equal(coverage.audio.status, 'partial');
  assert.deepEqual(coverage.audio.intervals_seconds, [[1, 2], [3, 4]]);
  assert.deepEqual(coverage.audio.gaps_seconds, [[0, 1], [2, 3], [4, 5]]);
});

test('only audio inside the requested edges can establish isolated coverage', async () => {
  for (const [a, b, wider] of [[1, 2, false], [0, 2, true], [1, 3, true], [0, 3, true]]) {
    const { coverage } = await batch([[head({}), ...clip(a, b)]], { start: 1, end: 2, modalities: ['audio'] });
    assert.equal(coverage.partial, wider);
    assert.equal(coverage.audio.edge_uncertain, wider);
    assert.equal(coverage.audio.status, wider ? 'partial' : 'present');
    assert.deepEqual(coverage.audio.intervals_seconds, [[a, b]]);
  }
});

test('unlabeled, missing and still-pending media are distinguished even without a cursor', async () => {
  for (const [header, status] of [[{ audio_status: 'pending' }, 'pending'], [{ has_audio: false }, 'absent'],
    [{ audio_status: 'present' }, 'missing']]) {
    const { coverage } = await batch([[head(header), image]]);
    assert.equal(coverage.frames.unlabeled, 1);
    assert.equal(coverage.audio.status, status);
    assert.equal(coverage.partial, true);
  }
  const { coverage } = await batch([[head({}), audio]]);
  assert.equal(coverage.frames.status, 'missing');
  assert.equal(coverage.audio.unlabeled, 1);
  assert.deepEqual(coverage.audio.intervals_seconds, []);
});

test('omitting fps leaves density unknown even when source_fps and some timestamps are available', async () => {
  const blocks = [head({ source_fps: 30, window_seconds: [0, 60] }), ...frame(0), ...frame(5), ...clip(0, 60)];
  const { coverage } = await batch([blocks], { end: 60, fps: undefined });
  assert.equal(coverage.partial, true);
  assert.equal(coverage.resolved_fps, null);
  assert.equal(coverage.frames.status, 'partial');
  assert.equal(coverage.frames.grid_gaps, null);
  assert.equal(coverage.frames.max_gap_seconds, 5);
  assert.equal(coverage.audio.status, 'present');
  const sound = await batch([[head({}), ...clip(0, 4)]], { fps: undefined, modalities: ['audio'] });
  assert.equal(sound.coverage.partial, false);
});

test('explicitly unknown metadata keeps labeled evidence without certifying full coverage', async () => {
  for (const key of ['window_seconds', 'timestamp_basis', 'has_audio', 'audio_status', 'frame_count']) {
    const { coverage, frame_count } = await batch([[head({ [key]: null }), ...frame(0), ...clip(0, 1)]], { end: 1 });
    assert.equal(frame_count, 1);
    assert.equal(coverage.frames.first_seconds, 0);
    assert.deepEqual(coverage.audio.intervals_seconds, [[0, 1]]);
    assert.equal(coverage.partial, true, key);
    assert.deepEqual(coverage.unknown_metadata, [key]);
  }
  const { coverage } = await batch([[head({ has_audio: null, audio_status: null }), ...frame(0)]], { end: 1 });
  assert.equal(coverage.audio.status, 'missing');
  const metadata = await batch([[head({ has_audio: null })]], { modalities: [] });
  assert.equal(metadata.coverage.partial, true);
  const frames = await batch([[head({ audio_status: null }), ...frame(0)]], { end: 1, modalities: ['frames'] });
  assert.equal(frames.coverage.partial, false);
  const unbounded = await batch([[head({}), ...frame(0), ...clip(0, 1)]], { end: undefined });
  assert.equal(unbounded.coverage.partial, true);
  for (const meta of [{ window_seconds: [1] }, { has_audio: 0 }, { audio_status: false },
    { frame_count: '1' }, { timestamp_basis: [] }]) {
    await assert.rejects(batch([[head(meta), ...frame(0)]]));
  }
});

test('4K source metadata does not overcharge smaller hosted PNGs or discount a full-size page', async () => {
  const png = (width, height) => {
    const prefix = Buffer.from('89504e470d0a1a0a0000000d494844520000000000000000', 'hex');
    prefix.writeUInt32BE(width, 16);
    prefix.writeUInt32BE(height, 20);
    return { ...image, data: prefix.toString('base64') };
  };
  const page = block => [head({ width: 3840, height: 2160, frame_count: 12 }),
    ...Array.from({ length: 12 }, (_, n) => [text(n + 's'), block]).flat()];
  const args = { modalities: ['frames'], end: 12 };
  const result = await batch([page(png(640, 360))], args);
  assert.equal(result.coverage.frames.count, 12);
  assert.equal(result.coverage.partial, false);
  for (const block of [png(3840, 2160), image, png(0, 0), { ...png(640, 360), mimeType: 'image/jpeg' }]) {
    await assert.rejects(batch([page(block)], args), /budget.*resolution/);
  }
  await assert.rejects(batch([page(png(640, 360))], args, { ...allowance(), tokens: 2000 }), /budget/);
  await assert.rejects(batch([page(png(3840, 2160))], { ...args, resolution: 360 }), /budget/);
  const explicit = await batch([page(image)], { ...args, resolution: 360 });
  assert.equal(explicit.coverage.partial, false);
});

test('an end label rounded to nine decimals retains evidence but cannot prove inclusion', async () => {
  const args = { end: 0.666666667, fps: 3, modalities: ['frames'] };
  const page = [head({}), ...frame(0), ...frame(0.333333333)];
  const exact = await batch([page], args);
  assert.equal(exact.coverage.partial, false);
  const rounded = await batch([[...page, ...frame(0.666666667)]], args);
  assert.equal(rounded.frame_count, 3);
  assert.equal(rounded.coverage.frames.status, 'partial');
  assert.equal(rounded.coverage.frames.edge_uncertain, true);
  await assert.rejects(batch([[...page, ...frame(0.666666669)]], args), /outside/);
  for (const [start, end, first, last] of [[0.5, 0.7, 0.5, 0.700000001],
    [0.8, 1, 0.799999999, 0.9], [28799.8, 28800, 28799.799999999, 28800.000000001]]) {
    const opts = { start, end, fps: 5, modalities: ['frames'] };
    const edge = await batch([[head({}), ...frame(first), ...frame(last)]], opts);
    assert.equal(edge.frame_count, 2);
    assert.equal(edge.coverage.frames.edge_uncertain, true);
    assert.equal(edge.coverage.partial, true);
    await assert.rejects(batch([[head({}), ...frame(start - 2e-9)]], opts), /outside/);
    await assert.rejects(batch([[head({}), ...frame(end + 2e-9)]], opts), /outside/);
  }
});

test('reject cycles, inconsistent pages, mismatched counts, labels and invalid continuations', async () => {
  const page = next_cursor => [head({ next_cursor })];
  await assert.rejects(batch([page('a'), page('b'), page('a')]), /cycle/);
  await assert.rejects(batch([page('a')], { cursor: 'a' }), /cycle/);
  for (const cursor of [false, 1, {}, ' ', 'x'.repeat(8193)]) await assert.rejects(batch([page(cursor)]), /cursor/);
  await assert.rejects(batch([[head({ source_fps: 24, next_cursor: 'p2' })], [head({ source_fps: 30 })]]), /Inconsistent/);
  await assert.rejects(batch([[head({ frame_count: 2 }), image]]), /frame count/);
  await assert.rejects(batch([[head({ has_audio: false }), audio]]), /contradicts/);
  await assert.rejects(batch([[head({}), text('Frame at 0 seconds.'), audio]]), /Unpaired/);
  await assert.rejects(batch([[head({}), ...frame(3), ...frame(2)]]), /out-of-order/);
  await assert.rejects(batch([[head({}), ...frame(5)]]), /outside/);
  await assert.rejects(batch([[head({}), image]], {}, allowance({ contextWindow: 1000, tokens: 900 })), /budget/);
});
