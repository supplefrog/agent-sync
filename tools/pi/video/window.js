'use strict';

const { frameLabel, audioLabel, inspectPage, makeResult } = require('./media.js');
const { check, diagnostic, errorKind, sourceExpired, MAX_PAGE_BYTES } = require('./hosted.js');

// Pi sees only a receipt until the request hook runs. Reserve room for the answer and
// other tools, including video calls in this turn that Pi hasn't accounted for yet.
function allowance(usage, queued = [], prior = []) {
  const remaining = usage?.tokens == null ? Infinity : usage.contextWindow - usage.tokens;
  let tokens = Math.min(128 * 1024, Math.floor(remaining / 2)), bytes = MAX_PAGE_BYTES;
  for (const call of queued) {
    tokens -= call.tokens;
    bytes -= call.bytes;
  }
  // Three batches total, including the current turn. Prior tokens are already in usage.
  const replay = 2 * MAX_PAGE_BYTES + bytes - prior.reduce((sum, page) => sum + page.bytes, 0);
  return { bytes, tokens, replay, prior };
}

// Approximate 32px patches with a margin, not a claim about the provider's tokenizer.
const patches = (width, height) => 96 + 2 * Math.ceil(width / 32) * Math.ceil(height / 32);
const pngHeader = Buffer.from('89504e470d0a1a0a0000000d49484452', 'hex');

function imageCost(block, { width, height }, resolution) {
  // The service reports source dimensions even when it returns smaller frames.
  // Read only the PNG signature and IHDR dimensions, never decode or modify pixels.
  if (block.mimeType === 'image/png') {
    const prefix = Buffer.from(block.data.slice(0, 32), 'base64');
    if (prefix.length === 24 && prefix.subarray(0, 16).equals(pngHeader)) {
      const w = prefix.readUInt32BE(16), h = prefix.readUInt32BE(20);
      if (w && h) return patches(w, h);
    }
  }
  if (!(width > 0 && height > 0)) return 1200;
  const scale = resolution ? resolution / Math.min(width, height) : 1;
  return patches(width * scale, height * scale);
}

function cost(blocks, metadata, resolution) {
  let bytes = 0, tokens = 0;
  for (const block of blocks) {
    const size = block.type === 'text' ? Buffer.byteLength(block.text) : block.data.length;
    bytes += size + 128;
    tokens += block.type === 'image' ? imageCost(block, metadata, resolution)
      : block.type === 'audio' ? Math.max(512, Math.ceil(size / 256))
      : 16 + Math.ceil(size / 3);
  }
  return { bytes, tokens };
}

function inspect(blocks, alias, modalities) {
  try { return inspectPage(blocks, alias, modalities); }
  catch { check(false, 'Invalid hosted video page or unrequested media.'); }
}

// Never copy arbitrary provider fields into a durable receipt. Only page-local counts,
// audio state and the continuation may change while walking a single hosted window.
function mergeHeader(header, { metadata: meta, frames }, modalities, unknown) {
  for (const key of ['window_seconds', 'timestamp_basis', 'frame_count', 'has_audio', 'audio_status']) {
    if (meta[key] === null) unknown.add(key);
  }
  const interval = meta.window_seconds;
  check(interval == null || (Array.isArray(interval) && interval.length === 2 && interval.every(Number.isFinite)
    && interval[0] >= 0 && interval[1] > interval[0]), 'Invalid video window metadata.');
  check(!modalities.includes('frames') || meta.frame_count == null || meta.frame_count === frames,
    'Hosted frame count does not match the returned images.');
  check(meta.has_audio == null || typeof meta.has_audio === 'boolean');
  for (const key of ['timestamp_basis', 'audio_status']) {
    check(meta[key] == null || (typeof meta[key] === 'string' && /^[a-z0-9_-]{1,64}$/i.test(meta[key])));
  }
  for (const key of ['duration_seconds', 'video_duration_seconds', 'audio_duration_seconds', 'width', 'height',
    'source_fps', 'has_audio', 'timestamp_basis', 'window_seconds']) {
    const value = meta[key];
    if (value == null) continue;
    if (!['has_audio', 'timestamp_basis', 'window_seconds'].includes(key)) check(Number.isFinite(value) && value >= 0);
    check(header[key] === undefined || JSON.stringify(header[key]) === JSON.stringify(value),
      'Inconsistent hosted source, timestamp basis or video window across pages.');
    header[key] = value;
  }
  if (meta.audio_status != null) header.audio_status = meta.audio_status;
  header.frame_count += frames;
}

// Only an immediately adjacent, matching label is evidence about a block's time.
// Leave the service's labels, bytes and ordering untouched in the actual attachment.
function timings(media) {
  const times = [], intervals = [];
  let clips = 0;
  for (let i = 0; i < media.length; i++) {
    const { type, text } = media[i];
    if (type === 'audio') clips++;
    if (type !== 'text') continue;
    const frame = frameLabel.exec(text);
    const audio = audioLabel.exec(text);
    if (frame) {
      const time = Number(frame[1] ?? frame[2]);
      check(media[i + 1]?.type === 'image' && Number.isFinite(time), 'Unpaired or invalid frame timestamp.');
      times.push(time);
    } else if (audio) {
      const start = Number(audio[1]), end = Number(audio[2]);
      check(media[i + 1]?.type === 'audio' && Number.isFinite(end) && end > start, 'Unpaired or invalid audio interval.');
      intervals.push([start, end]);
    }
  }
  return { times, intervals, clips };
}

function gapsIn(intervals, start, end) {
  const gaps = [];
  for (const [a, b] of [...intervals].sort((x, y) => x[0] - y[0])) {
    if (start < a && start < end) gaps.push([start, Math.min(a, end)]);
    start = Math.max(start, b);
  }
  if (start < end) gaps.push([start, end]);
  return gaps;
}

function coverage(header, media, request, pages, stop, unknown, failure) {
  const { cursor, modalities, fps } = request;
  const rate = fps === 'source' ? header.source_fps : fps;
  const start = request.start ?? 0, end = request.end ?? header.window_seconds?.[1];
  const mismatch = header.window_seconds && (header.window_seconds[0] !== start || header.window_seconds[1] !== end);
  const result = { pages, stop, continued: !!cursor, partial: !!(cursor || header.next_cursor || mismatch),
    requested_fps: fps, resolved_fps: rate ?? null };
  if (unknown.size) {
    result.unknown_metadata = [...unknown];
    if (!modalities.length) result.partial = true;
  }
  if (failure) {
    result.partial = true;
    result.failed_page = pages + 1;
    result.error_kind = failure.kind;
    result.diagnostic = failure.message;
    result.requested_window_seconds = [start, end];
    result.unread = 'Failed and following pages unread; time bounds unknown. Do not retry automatically.';
  }
  const uncertain = !!failure || end == null || unknown.has('window_seconds') || unknown.has('timestamp_basis');
  if (mismatch) {
    result.requested_window_seconds = [start, end];
    result.uncovered_seconds = gapsIn([header.window_seconds], start, end);
  }
  const { times, intervals, clips } = timings(media);
  if (modalities.includes('frames')) {
    const count = header.frame_count, unlabeled = count - times.length;
    const first = times[0], last = times.at(-1);
    let maxGap = 0, gaps = 0;
    // A research grid is not a source frame clock. Flag holes relative to the request,
    // not a synthetic count of missing source frames. Allow nanosecond label rounding.
    const step = rate ? 1 / rate : Infinity;
    const edgeUncertain = first < start || last >= end;
    // A decimal 1 ns offset can round up by a floating-point unit on either clock.
    const tolerance = seconds => 1e-9 + Number.EPSILON * Math.max(1, seconds);
    check(!(start - first > tolerance(start) || last - end > tolerance(end)),
      'Hosted frame timestamp outside requested window.');
    for (let i = 1; i < times.length; i++) {
      const gap = times[i] - times[i - 1];
      check(gap > 0, 'Repeated or out-of-order hosted frame timestamps.');
      maxGap = Math.max(maxGap, gap);
      if (gap > step + 1e-8) gaps++;
    }
    if (!cursor && first - start >= step - 1e-8) gaps++;
    if (!header.next_cursor && end - last > step + 1e-8) gaps++;
    const incomplete = !rate || uncertain || edgeUncertain || unknown.has('frame_count') || unlabeled || gaps;
    const status = !count ? (failure || header.next_cursor ? 'pending' : 'missing') : incomplete ? 'partial' : 'sampled';
    result.frames = { status, count, unlabeled, edge_uncertain: edgeUncertain, first_seconds: first, last_seconds: last,
      max_gap_seconds: times.length > 1 ? maxGap : null, grid_gaps: rate ? gaps : null, source_frames_verified: false };
    if (status !== 'sampled') result.partial = true;
  }
  if (modalities.includes('audio')) {
    check(!clips || header.has_audio !== false, 'Hosted audio contradicts source metadata.');
    const gaps = gapsIn(intervals, start, end);
    const pending = header.audio_status === 'pending' || (!clips && !!(failure || header.next_cursor));
    const edgeUncertain = intervals.some(([a, b]) => a < start || b > end);
    const incomplete = uncertain || edgeUncertain || unknown.has('has_audio') || unknown.has('audio_status') ||
      gaps.length || intervals.length !== clips || (header.audio_status && header.audio_status !== 'present');
    const status = !clips ? (header.has_audio === false ? 'absent' : pending ? 'pending' : 'missing')
      : incomplete ? 'partial' : 'present';
    result.audio = { status, clips, edge_uncertain: edgeUncertain, unlabeled: clips - intervals.length, intervals_seconds: intervals, gaps_seconds: gaps };
    if (status !== 'present') result.partial = true;
  }
  return result;
}

async function readWindow(read, alias, request, budget, saved) {
  const { start, end, resolution, modalities, auto_page } = request;
  let { cursor, fps } = request;
  const header = { frame_count: 0 }, unknown = new Set();
  if (fps === 'source') {
    const probe = inspect(await read({ modalities: [] }), alias, []);
    fps = probe.metadata.source_fps;
    check(probe.metadata.next_cursor == null && Number.isFinite(fps) && fps > 0 && fps <= 60,
      'Native metadata must supply source_fps in (0, 60]. No rate guessed or capped.');
    header.source_fps = fps;
  }
  if (saved === false) header.reference_saved = false;
  if (request.reused) header.upload_reused = true;
  const seen = new Set([cursor]);
  const media = [];
  const deadline = performance.now() + 60_000;
  let pages = 0, bytes = 1024, tokens = 512, stop, failure;
  for (;;) {
    let blocks;
    try {
      blocks = await read({ start, end, resolution, fps, modalities, cursor });
    } catch (error) {
      if (request.reused && sourceExpired(error)) throw error;
      const kind = errorKind(error);
      if (!pages || (kind !== 'technical' && kind !== 'opaque')) throw error;
      failure = { kind, message: diagnostic(error) };
      stop = 'page_error';
      break;
    }
    const page = inspect(blocks, alias, modalities);
    const next = page.metadata.next_cursor ?? null;
    check(next === null || (typeof next === 'string' && next.trim() && Buffer.byteLength(next) <= 8192),
      'Invalid hosted video continuation cursor.');
    check(!seen.has(next), 'Hosted video cursor cycle. Stop; do not retry.');
    const size = cost(blocks, page.metadata, resolution);
    // A page is indivisible. On overflow keep its *input* cursor, never the one after it.
    if (bytes + size.bytes > budget.bytes || tokens + size.tokens > budget.tokens) {
      check(pages > 0, 'One video page exceeds remaining byte or context budget. ' +
        'Free context or request a new window with shorter duration or lower resolution.');
      stop = bytes + size.bytes > budget.bytes ? 'byte_budget' : 'context_budget';
      break;
    }
    mergeHeader(header, page, modalities, unknown);
    for (const block of page.media) media.push(block);
    pages++;
    bytes += size.bytes;
    tokens += size.tokens;
    cursor = next;
    if (!cursor) break;
    if (end === undefined || auto_page === false) { stop = 'single_page'; break; }
    if (performance.now() >= deadline) { stop = 'time_budget'; break; }
    seen.add(cursor);
  }
  // A failed continuation is unread, not a cursor to publish or automatically follow.
  header.next_cursor = failure ? null : cursor;
  header.coverage = coverage(header, media, request, pages, stop, unknown, failure);
  // Plan eviction before sealing the receipt. Apply only after final authorization.
  let retire = 0, retiredMedia = 0, room = budget.replay;
  while (bytes > room && retire < budget.prior.length) {
    const page = budget.prior[retire++];
    room += page.bytes;
    if (page.details.blocks.some(block => block.type !== 'text')) retiredMedia++;
  }
  if (retiredMedia) header.retired_prior_media_results = retiredMedia;
  const blocks = [{ type: 'text', text: JSON.stringify(header) }, ...media];
  return { ...makeResult(blocks, alias, modalities), tokens, bytes, retire };
}

module.exports = { readWindow, allowance };
