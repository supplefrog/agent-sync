'use strict';

// Adapted from 2h2d-co/pi-openai-codex-compat (MIT), 6f9f28098bd7200706e7c01cd9361099d281f88e:
// video-view-client.ts and codex-transport/codex-transport-request-headers.ts.
const fs = require('node:fs/promises');
const { createHash } = require('node:crypto');
const os = require('node:os');
const path = require('node:path');
const timers = require('node:timers/promises');
const { frameLabel, audioLabel } = require('./media.js');

const API = 'https://chatgpt.com/backend-api';
const MAX_BYTES = 512 * 1024 * 1024;
const MAX_PAGE_BYTES = 16 * 1024 * 1024;
const MAX_ERROR_BYTES = 64 * 1024;
const RETRY_BUDGET = 60_000;
const record = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const identifier = v => typeof v === 'string' && /^[a-zA-Z0-9_-]+$/.test(v);

// Only messages constructed here are safe for a transcript. Never read a caught object's fields.
const diagnostics = new WeakMap();
function videoError(message, kind = 'integrity', transient = false, expired = false) {
  const error = new Error(message);
  diagnostics.set(error, { message, kind, transient, expired });
  return error;
}
function diagnostic(error) {
  return diagnostics.get(error)?.message ?? 'OpenAI video request failed.';
}
function errorKind(error) {
  return diagnostics.get(error)?.kind ?? 'integrity';
}
function sourceExpired(error) {
  const failure = diagnostics.get(error);
  return failure?.kind === 'technical' && failure.expired;
}
function check(ok, message = 'Invalid response from OpenAI Video Understanding.') {
  if (!ok) throw videoError(message);
}

function login(token) {
  try {
    const parts = token.split('.');
    if (parts.length === 3 && parts.every(identifier)) {
      const claims = JSON.parse(Buffer.from(parts[1], 'base64url').toString('utf8'));
      const { chatgpt_account_id: account, chatgpt_user_id: user } = claims['https://api.openai.com/auth'];
      if (identifier(account) && identifier(user) && typeof claims.sub === 'string' && claims.sub.trim()) {
        // A workspace has multiple users. Token refresh must preserve the entire principal.
        return { account, principal: JSON.stringify([account, user, claims.sub]) };
      }
    }
  } catch { /* Never expose token parsing errors. */ }
  throw videoError('A current OpenAI Codex ChatGPT login is required.');
}

// Never let an upload response select an arbitrary destination or supply credentials.
function storageUrl(value, token) {
  check(typeof value === 'string' && !value.includes(token) && /^https:\/\/(?:files|sdmntpr[a-z0-9]+)\.oaiusercontent\.com\/[^\s\\#]+$/.test(value)
    && new URL(value).search, 'Invalid OpenAI storage URL.');
  return value;
}

function storageHeaders(fields, size) {
  const headers = new Headers({ 'x-ms-blob-type': 'BlockBlob', 'content-length': String(size) });
  check(fields == null || record(fields), 'Invalid upload headers.');
  for (const [key, value] of Object.entries(fields ?? {})) {
    const name = key.toLowerCase();
    check(typeof value === 'string' && (
      (name === 'x-ms-blob-type' && value === 'BlockBlob') ||
      (name === 'x-ms-version' && /^[0-9.-]+$/.test(value)) ||
      (name === 'content-type' && /^(?:video\/(?:mp4|webm)|application\/octet-stream)$/.test(value))
    ), 'Unexpected OpenAI storage header.');
    headers.set(name, value);
  }
  return headers;
}

async function localVideo(file, approved, use) {
  const windows = process.platform === 'win32';
  check(typeof file === 'string' && path.isAbsolute(file) && !/^[/\\]{2}/.test(file)
    && (!windows || /^[a-z]:[/\\][^:]+$/i.test(file)), 'Expected an absolute local video path.');
  const ext = path.extname(file).toLowerCase();
  check(ext === '.mp4' || ext === '.webm', 'Expected an MP4 or WebM file.');
  const before = await fs.lstat(file);
  check(before.isFile() && !path.relative(file, await fs.realpath(file)), 'Expected a regular local file.');
  // Keep one open handle from magic check through PUT. Never reopen a path after the network round trip.
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants;
  const handle = await fs.open(file, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  try {
    const stat = await handle.stat();
    const { size, dev, ino } = stat;
    const expected = approved ?? before;
    check(dev === expected.dev && ino === expected.ino && stat.mtimeMs === expected.mtimeMs &&
      stat.ctimeMs === expected.ctimeMs && (!approved || size === expected.size), 'The video changed before upload.');
    check(size > 0 && size <= MAX_BYTES, 'Expected a nonempty video no larger than 512 MiB.');
    const { buffer, bytesRead } = await handle.read(Buffer.alloc(512), 0, 512, 0);
    const head = buffer.subarray(0, bytesRead);
    check(ext === '.mp4'
      ? head.length >= 16 && head.readUInt32BE() >= 16 && head.readUInt32BE() <= size
        && head.toString('latin1', 4, 8) === 'ftyp' && /^(?:iso.|mp4.|avc1|M4V |dash|MSNV)$/.test(head.toString('latin1', 8, 12))
      : head.length >= 11 && head.readUInt32BE() === 0x1a45dfa3 && head.includes(Buffer.from('4282847765626d', 'hex')),
    'File contents do not match the video type.');
    return await use(handle, stat, ext, head);
  } finally {
    await handle.close();
  }
}

function parse(text, allowProse = false) {
  // JSON.parse silently keeps the last duplicate. Count unescaped key terminators
  // in valid JSON and compare to surviving object members, including nested objects.
  let parsed, members = 0;
  try {
    parsed = JSON.parse(text, (_, value) => {
      if (record(value)) members += Object.keys(value).length;
      return value;
    });
  } catch {
    if (allowProse) return;
    throw videoError('Invalid JSON from OpenAI Video Understanding.');
  }
  let inside = false;
  for (const token of text.matchAll(/\\.|"(\s*:)?/g)) {
    if (token[0][0] !== '"') continue;
    if (inside && token[1]) members--;
    inside = !inside;
  }
  check(members === 0, 'Ambiguous video response; do not retry.');
  return parsed;
}

// Classify provider text, never quote or fingerprint it.
const technicalCodes = new Set([
  'INVALID_TIME_RANGE', 'OUT_OF_RANGE', 'INVALID_CURSOR', 'UNSUPPORTED_FORMAT', 'INVALID_VIDEO',
  'DECODE_ERROR', 'TIMEOUT', 'INTERNAL_ERROR', 'UNAVAILABLE', 'SOURCE_NOT_FOUND', 'SOURCE_EXPIRED',
]);
const knownCodes = new Set([
  ...technicalCodes, 'RATE_LIMITED', 'INVALID_ARGUMENT', 'INVALID_REQUEST', 'INVALID_PARAMS',
  'INVALID_SOURCE_REF', 'NOT_FOUND', 'PERMISSION_DENIED', 'UNAUTHORIZED', 'FORBIDDEN',
  'CONTENT_POLICY_VIOLATION', 'POLICY_VIOLATION',
]);
const restrictions = [
  [/\b(polic(?:y|ies)|violat(?:e[sd]?|ing|ions?)|safety|moderation|content ?filter(?:ed)?|unsafe|blocked|refused|refusal)\b/i, 'policy or safety restriction; do not retry'],
  [/\b(denied|forbidden|prohibited|unauthenticated|unauthori[sz]ed|not (?:allowed|permitted|authori[sz]ed)|restricted|disallowed|(?:access|permission)denied|(?:do not|don['’]t|does not|doesn['’]t) have\b[^.\n]{0,32}\b(?:permissions?|access)|insufficient permissions?|no (?:permission|access)|(?:http)?(?:40[13]|451))\b/i, 'access denied; do not retry'],
];
const categories = [
  [/\b(decode|decoding|unsupported (?:format|video|media|codec)|invalid video|invalid data found when processing input|corrupt(?:ed)? (?:input )?packet|invalid nal|missing picture|moov atom|ffmpeg|ffprobe|avformat|avcodec|empty output)\b/i, 'media format or decoding error'],
  [/\b(unable to seek|seek(?:ing)? (?:failed|error)|end must be|less than or equal to (?:video )?duration|cursor (?:is )?(?:no longer |in)?valid|invalid (?:cursor|(?:time )?range)|out of (?:range|bounds))\b/i, 'seek, cursor or range error'],
  [/\b(too (?:large|long|many frames)|(?:frame|size|duration) limit|exceeds? (?:the )?(?:maximum|limit))\b/i, 'size or duration limit'],
  [/\b(timeout|timed out|deadline exceeded)\b/i, 'request timed out'],
  [/\b(internal (?:server )?error|unavailable|overloaded|broken pipe|(?:http ?)?50[234])\b/i, 'service failure'],
];
const signals = ['audio', 'video', 'frame', 'packet', 'seek', 'cursor', 'duration', 'range', 'codec', 'stream', 'format', 'timestamp'];
const populated = value => value != null && value !== '' && !(Array.isArray(value) && !value.length);
const normalized = key => key.replace(/[_-]/g, '').toLowerCase();
const diagnosticField = /(?:status|statuscode|warnings?|notices?|messages?|reason|details?|description|cause|subcode|errors?|errorcode|diagnostics?|alerts?)$/;
const denialFlag = /^(?:access|permission|policy|content|safety|is)?(?:denied|blocked|restricted|refused|refusal|violation|ratelimited)$/;
const normalizeText = text => text.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]/g, ' ');

const statusField = /(?:status(?:code)?|code|http|errors?|response)$/;
const jsonContainer = /^\s*[\[{]/;
const MAX_FRAGMENT_DEPTH = 4;

function inspectText(value) {
  const text = normalizeText(value);
  const restriction = restrictions.find(([pattern]) => pattern.test(text))?.[1];
  if (restriction) throw videoError('Video ' + restriction + '.', 'restricted');
}

// Only a reset inside a string can leave an unfinished service label.
function labelPrefix(value) {
  const frame = /^Frame at \d+(?:\.\d*)?(.*)$/.exec(value);
  if (frame) return ' seconds.'.startsWith(frame[1]);
  return /^Audio \[\d+(?:\.\d*)?(?:s(?:,\s*(?:\d+(?:\.\d*)?s?)?)?)?$/.test(value);
}

// A reset can cut through a string or escape. Decode complete escapes even in
// the final token. Only decoded string values can contain another JSON layer.
function inspectFragment(text, inspect, depth) {
  const structured = jsonContainer.test(text);
  let start = 0, quoted = false, key = '', media = false, data;
  for (const { index, 0: mark } of text.matchAll(/\\[\s\S]|"|$/g)) {
    if (mark.startsWith('\\')) continue;
    const raw = text.slice(start, index);
    if (quoted) {
      const value = raw.replace(/\\(?:["\\/bfnrt]|u[\da-fA-F]{4})/g, escape => JSON.parse('"' + escape + '"'));
      const member = structured && mark && /^\s*:\s*(?:(false|null)\b)?/.exec(text.slice(index + 1));
      if (member) {
        key = value;
        if (!member[1]) {
          inspect(key);
          if (denialFlag.test(normalized(key))) inspect('restricted');
        }
      } else {
        if (key === 'type' && (value === 'image' || value === 'audio')) media = true;
        if (key === 'data' && !data && /^[A-Za-z0-9+/]+={0,2}$/.test(value)) data = value;
        else if (mark || !labelPrefix(value)) inspect(value, statusField.test(normalized(key)), depth + 1);
        key = '';
      }
    } else {
      // Keep prose evidence, but don't read dimensions or window bounds as HTTP codes.
      inspectText(structured ? raw.replace(/([:\[,]\s*)-?\d[\d.eE+-]*/g, '$1') : raw);
      const code = /^\s*:\s*(?:\[\s*)?(4\d\d)\b/.exec(raw);
      if (code && statusField.test(normalized(key))) inspect(code[1], true);
      if (!/^\s*:\s*$/.test(raw)) key = '';
    }
    // Media fields can arrive in either order. Never exempt arbitrary error.data.
    if (!mark || (!quoted && /[{}]/.test(raw))) {
      if (data && !media) inspect(data);
      data = undefined;
      media = false;
    }
    start = index + 1;
    quoted = !quoted;
  }
}

// Denials outrank diagnostics and retries, even outside known protocol fields.
// Keep numeric dimensions/times distinct from HTTP statuses and never scan media bytes.
function checkRestrictions(root, partial = false) {
  let clientError = false;
  function inspect(value, status = false, depth = MAX_FRAGMENT_DEPTH) {
    if (status && (typeof value === 'number' || typeof value === 'string') && /^4\d\d$/.test(value)) {
      clientError = true;
      value = String(value);
    }
    if (typeof value === 'string') {
      if (frameLabel.test(value) || audioLabel.test(value)) return;
      if (/^\s*[\[{"]/.test(value)) {
        const nested = parse(value, true);
        if (nested !== undefined) return inspect(nested, status, depth + 1);
      }
      if (depth === 0 || (depth < MAX_FRAGMENT_DEPTH && jsonContainer.test(value))) {
        return inspectFragment(value, inspect, depth);
      }
      inspectText(value);
    } else if (Array.isArray(value)) {
      for (const item of value) inspect(item, status, depth);
    } else if (record(value)) {
      for (const [key, item] of Object.entries(value)) {
        if (item === false || item == null) continue;
        if (key === 'data' && (value.type === 'image' || value.type === 'audio') && validBlock(value)) continue;
        inspect(key);
        const name = normalized(key);
        if (denialFlag.test(name)) inspect('restricted');
        inspect(item, statusField.test(name), depth);
      }
    }
  }
  inspect(root, false, partial ? 0 : MAX_FRAGMENT_DEPTH);
  return clientError;
}

function providerFields(records, content = [], envelope = [records, content]) {
  const clientError = checkRestrictions(envelope);
  const fields = [], codes = [], layers = [];
  // JSON mirrors can contain durations, dimensions and cursors. Never scan them as prose.
  let malformed;
  for (const item of content) {
    // Protocol block types are not provider prose or signal tags.
    if (record(item)) {
      const { type, ...fields } = item;
      if (['text', 'image', 'audio'].includes(type)) records.push(fields);
    }
    if (item?.type !== 'text' || typeof item.text !== 'string' || frameLabel.test(item.text) || audioLabel.test(item.text)) continue;
    const value = item.text.trimStart();
    if (!value.startsWith('{')) fields.push(value);
    else {
      try { records.push(parse(value)); } catch (error) { malformed = error; }
    }
  }
  for (const data of records) {
    if (!record(data)) continue;
    layers.push(data);
    if (record(data.data)) records.push(data.data);
    for (const [key, value] of Object.entries(data)) {
      if (!populated(value)) continue;
      const name = normalized(key);
      if (name === 'code' || name === 'errorcode') codes.push(value);
      else if (diagnosticField.test(name) || name === 'type' || name === 'category') {
        if (typeof value === 'string') fields.push(value);
        else fields.push(JSON.stringify(value, (key, item) => {
          if (item == null || (item === false && denialFlag.test(normalized(key)))) return;
          if (key === 'code' || key === 'error_code') codes.push(item);
          else return item;
        }));
      }
    }
  }
  const text = normalizeText(fields.join('\n'));
  if (malformed) throw malformed;
  return { layers, text, codes, clientError };
}

function providerError({ text, codes, clientError }, layer = 'MCP', retryable = true, expired = false) {
  const code = codes.find(value => knownCodes.has(value));
  const rate = code === 'RATE_LIMITED' || /\b(rate limit(?:ed| exceeded)?|too many requests|429)\b/i.test(text);
  const category = !rate && categories.find(([pattern]) => pattern.test(text))?.[1];
  if (technicalCodes.has(code) || category) {
    const detail = [code, category].filter(Boolean).join(': ');
    const transient = retryable && !clientError && !rate && (code === 'TIMEOUT' || code === 'UNAVAILABLE');
    const confirmed = expired && (code === 'SOURCE_EXPIRED' || code === 'SOURCE_NOT_FOUND');
    const advice = confirmed ? ' Hosted upload expired or missing; a new upload requires fresh approval.' : '';
    return videoError(layer + ' ' + detail + '.' + advice, 'technical', transient, confirmed);
  }
  const tags = signals.filter(word => new RegExp('\\b' + word + '\\b', 'i').test(text));
  const reason = rate ? 'unconfirmed rate limit; do not retry' : 'signals: ' + (tags.join(', ') || 'empty');
  return videoError([layer, code].filter(Boolean).join(' ') + ': ' + reason + '; cause unknown; stop and ask the user.', 'opaque');
}

// Success is stricter than an error diagnostic. Only file endpoints have upload statuses.
const successStatus = /^(?:2\d\d|ok|success|succeeded|ready|complete|completed|uploaded|processed)$/i;
const successFields = new Map([
  ['status', successStatus], ['code', successStatus], ['statuscode', /^2\d\d$/],
  ['httpstatus', /^2\d\d$/], ['httpstatuscode', /^2\d\d$/],
  ['audiostatus', /^(?:not_requested|present|pending|missing|absent|partial|no_audio)$/],
  ['finishreason', /^(?:stop|complete|completed)$/],
]);
function checkAccess(fields, upload, expired = false, retryable = true) {
  const { layers } = fields;
  check(!layers.some(data => populated(data.warning) || populated(data.warnings)),
    'Unresolved video warning; stop, do not retry.');
  if (layers.some(data => data.error_code != null || data.error != null || populated(data.errors) ||
      data.error_message || data.isError || knownCodes.has(data.code) || /^(?:error|failed|failure)$/i.test(data.status))) {
    throw providerError(fields, 'MCP', retryable, expired);
  }
  for (const data of layers) {
    for (const [key, value] of Object.entries(data)) {
      if (!populated(value) || (key === 'isError' && value === false)) continue;
      const name = normalized(key);
      if (data === upload && ((key === 'status' && value === 'retry') ||
        (key === 'retrieval_index_status' && value === 'pending'))) continue;
      const allowed = successFields.get(name);
      if (allowed) check((typeof value === 'string' || typeof value === 'number') && allowed.test(value),
        'Unresolved video status; stop, do not retry.');
      else if (diagnosticField.test(name)) throw videoError('Unresolved video message; stop, do not retry.');
    }
  }
}

// Only an unambiguous server throttle can authorize retry, never prose or a mixed denial.
function throttle(result) {
  const { structuredContent: info, content } = result;
  const rate = text => typeof text === 'string' && /^(?:rate[ _]limit(?:ed| exceeded)?|too many requests)[.!]?$/i.test(text);
  return info?.error_code === 'RATE_LIMITED'
    && Object.keys(result).every(key => ['isError', 'structuredContent', 'content'].includes(key))
    && Object.keys(info).every(key => ['error_code', 'retry_after_seconds', 'message'].includes(key))
    && (info.message === undefined || rate(info.message))
    && content.every(item => item?.type === 'text' && rate(item.text) && Object.keys(item).length === 2);
}

// Only a clean, structured expiry can authorize another whole-file upload.
// Diagnostic text, mixed errors and generic HTTP 404s are never permission.
function expiry(info, content = []) {
  const code = info?.error_code ?? info?.code;
  if (code !== 'SOURCE_EXPIRED' && code !== 'SOURCE_NOT_FOUND') return false;
  const message = code === 'SOURCE_EXPIRED'
    ? /^(?:the )?(?:video )?source (?:has )?expired[.!]?$/i
    : /^(?:the )?(?:video )?source (?:was )?not found[.!]?$/i;
  const matches = value => typeof value === 'string' && message.test(normalizeText(value.trim()));
  return Object.keys(info).every(key => key === 'error_code' || key === 'code'
    ? info[key] === code : (key === 'message' || key === 'error_message') && matches(info[key]))
    && content.every(item => item.type === 'text' && Object.keys(item).length === 2 && matches(item.text));
}

// A 503 or UNAVAILABLE must not mask another diagnostic, even a decoding failure.
function outageMessage(text) {
  return typeof text === 'string' &&
    /^(?:503[ :]+)?(?:service (?:is )?)?(?:(?:temporarily )?unavailable|overloaded)(?:\. Please try again)?[.!]?$/i.test(text.trim());
}
function unavailable(info, content = []) {
  return (info?.error_code ?? info?.code) === 'UNAVAILABLE'
    && Object.entries(info).every(([key, value]) => key === 'error_code' || key === 'code'
      ? value === 'UNAVAILABLE' : (key === 'message' || key === 'error_message') && outageMessage(value))
    && content.every(item => item.type === 'text' && Object.keys(item).length === 2 && outageMessage(item.text));
}

// The sessionless MCP endpoint responds with JSON or one JSON-RPC reply via SSE.
function rpcResult(body, view) {
  const json = body.trimStart().startsWith('{');
  if (!json) check(body.split(/\r?\n/).every(line =>
    !line || line.startsWith(':') || line.startsWith('data:') || /^event: ?message$/.test(line)),
    'Ambiguous video event; do not retry.');
  const messages = json ? [body] : body.split(/\r?\n\r?\n/).map(event =>
    event.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5)).join('\n')
  ).filter(Boolean);
  check(messages.length === 1);
  const rpc = parse(messages[0]);
  const result = rpc?.result;
  const { content, structuredContent: info, isError } = result ?? {};
  const fields = providerFields([info, result, rpc?.error, rpc], Array.isArray(content) ? content : [], rpc);
  check(record(rpc) && rpc.jsonrpc === '2.0' && rpc.id === 1, 'OpenAI rejected the video request.');
  if ('error' in rpc) {
    check(record(rpc.error) && !('result' in rpc));
    const code = rpc.error.code;
    const standard = Number.isInteger(code) && (code === -32700 || (code >= -32603 && code <= -32600)
      || (code >= -32099 && code <= -32000));
    throw providerError(fields, standard ? `JSON-RPC ${code}` : 'JSON-RPC',
      !view || (Object.keys(rpc).length === 3 && unavailable(rpc.error)));
  }
  check(record(result) && Array.isArray(content) && (isError === undefined || typeof isError === 'boolean')
    && (info == null || record(info)) && content.every(validBlock));
  check(!isError || Object.keys(rpc).length === 3, 'Ambiguous video error envelope; do not retry.');
  if (isError && throttle(result)) return result;
  const cleanError = isError !== false && Object.keys(rpc).length === 3
    && Object.keys(result).every(key => ['isError', 'structuredContent', 'content'].includes(key));
  checkAccess(fields, undefined, cleanError && expiry(info, content), !view || (cleanError && unavailable(info, content)));
  return result;
}

function viewArgs({ source_ref, start, end, fps, resolution, modalities, cursor }, safe) {
  check(safe(source_ref) && (cursor === undefined || safe(cursor))
    && (start === undefined || (Number.isFinite(start) && start >= 0))
    && (end === undefined || (Number.isFinite(end) && end > (start ?? 0)))
    && (fps === undefined || (Number.isFinite(fps) && fps > 0 && fps <= 60))
    && (resolution === undefined || (Number.isInteger(resolution) && resolution >= 16 && resolution <= 2048))
    && Array.isArray(modalities) && modalities.every(m => m === 'frames' || m === 'audio'),
  'Invalid video_view arguments.');
  return { source_ref, start, end, fps, resolution, modalities: [...modalities], cursor };
}

function validBlock(item) {
  if (!record(item)) return false;
  const { type, text, data, mimeType } = item;
  if (type === 'text') return typeof text === 'string';
  return (type === 'image' || type === 'audio') && typeof mimeType === 'string'
    && mimeType.startsWith(`${type}/`) && /^[a-z]+\/[\w.-]+$/.test(mimeType)
    && typeof data === 'string' && data.length > 0 && data.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(data);
}

function page(content, safe) {
  check(content[0]?.type === 'text' && typeof content[0].text === 'string');
  if (!content[0].text.trimStart().startsWith('{')) throw providerError(providerFields([], content));
  const metadata = parse(content[0].text);
  check(record(metadata));
  const body = content.slice(1);
  check(body.every(item => item?.type !== 'text' || frameLabel.test(item.text) || audioLabel.test(item.text)),
    'Unrecognized video page text; stop, do not retry.');
  check(safe(JSON.stringify(metadata)));
  return content.map(item => {
    const { type, text, data, mimeType } = item;
    if (type === 'text') {
      check(safe(text));
      return { type, text };
    }
    check(safe(mimeType));
    return { type, data, mimeType };
  });
}

function putTimeout(size) {
  return Math.min(900_000, Math.max(120_000, Math.ceil(size / (1024 * 1024)) * 2000));
}

// A held file descriptor prevents pathname substitution but not concurrent writes.
async function checkUnchanged(handle, stat) {
  const now = await handle.stat();
  check(now.size === stat.size && now.mtimeMs === stat.mtimeMs && now.ctimeMs === stat.ctimeMs,
    'The video changed before upload.');
}

async function snapshot(handle, stat, head, signal) {
  let bytes;
  try { bytes = Buffer.alloc(stat.size); }
  catch { throw videoError('Not enough memory for the upload snapshot. Nothing uploaded.', 'technical'); }
  for (let i = 0; i < bytes.length;) {
    signal?.throwIfAborted();
    const { bytesRead } = await handle.read(bytes, i, Math.min(1024 * 1024, bytes.length - i), i);
    check(bytesRead > 0, 'The video changed before upload.');
    i += bytesRead;
  }
  check(bytes.subarray(0, head.length).equals(head), 'The video changed before upload.');
  await checkUnchanged(handle, stat);
  // Stream slices of the snapshot so fetch doesn't copy another file-sized buffer.
  return {
    sha256: () => createHash('sha256').update(bytes).digest('hex'),
    async *body() {
      for (let i = 0; i < bytes.length; i += 65536) yield bytes.subarray(i, i + 65536);
    },
  };
}

function createClient({ token, signal, beforeRetry, beforeMetadata, beforeUpload, checkpoint, fetch: send = globalThis.fetch }) {
  const { account } = login(token);
  const safe = s => typeof s === 'string' && s.trim() && !s.includes(token) && !/https?:|[?&]sig=/i.test(s);
  const headers = new Headers({
    authorization: `Bearer ${token}`, 'chatgpt-account-id': account, originator: 'pi',
    'user-agent': `pi (${os.platform()} ${os.release()}; ${os.arch()})`,
    accept: 'application/json, text/event-stream', 'content-type': 'application/json',
  });

  // Fetch exceptions, abort reasons, HTTP bodies and service messages can all contain secrets.
  async function limited(stage, ms, work) {
    const timeout = ms ? AbortSignal.timeout(ms) : undefined;
    const active = signal && timeout ? AbortSignal.any([signal, timeout]) : signal ?? timeout;
    try {
      active?.throwIfAborted();
      const value = await work(active);
      active?.throwIfAborted();
      return value;
    } catch (error) {
      if (signal?.aborted) throw new DOMException('Video request cancelled.', 'AbortError');
      let failure = diagnostics.get(error);
      if (timeout?.aborted && (!failure || failure.transient)) {
        failure = { kind: 'technical', message: 'request timed out.', transient: true };
      }
      if (!ms && failure) throw error;
      throw videoError(`OpenAI ${stage} failed: ${failure?.message ?? 'unexpected request failure.'}`,
        failure?.kind, failure?.transient, failure?.expired);
    }
  }

  async function request(url, init, view = false) {
    init.signal.throwIfAborted();
    let response;
    try {
      response = await send(url, { ...init, redirect: 'manual', credentials: 'omit' });
    } catch {
      throw videoError('network request failed.', 'technical', true);
    }
    const { status } = response;
    if (response.redirected || response.type === 'opaqueredirect' || (status >= 300 && status < 400)) {
      response.body?.cancel().catch(() => {});
      throw videoError('Unexpected HTTP redirect; do not retry.');
    }
    check(Number.isInteger(status) && status >= 100 && status <= 599, 'invalid HTTP status.');
    const http = `${init.method} HTTP ${status}`;
    if ([401, 403, 451].includes(status)) {
      response.body?.cancel().catch(() => {});
      throw videoError(http + '; access denied, do not retry.', 'restricted');
    }
    check(status >= 200, http + '.');
    // Limit decoded bytes as they arrive, even with compression or no Content-Length.
    const page = response.ok && init.method !== 'PUT';
    const limit = page ? MAX_PAGE_BYTES : MAX_ERROR_BYTES;
    const chunks = [];
    let size = 0, interrupted = false, oversized = false;
    try {
      for await (const chunk of response.body ?? []) {
        chunks.push(chunk.subarray(0, limit - size));
        size += chunk.length;
        if (size > limit) {
          oversized = true;
          break;
        }
      }
    } catch { interrupted = true; }
    const body = Buffer.concat(chunks).toString('utf8');
    if (interrupted || oversized || !page) {
      // A reset may leave a whole event, a partial JSON document or just prose.
      const evidence = /^data:/m.test(body) ? body.split(/\r?\n/).map(line => line.replace(/^data: */, '')) : body;
      const clientError = checkRestrictions(evidence, interrupted || oversized);
      check(!oversized, page ? 'Response exceeds 16 MiB. Use a shorter window or lower resolution.'
        : 'Oversized HTTP response; do not retry.');
      if (interrupted) throw videoError('network response interrupted.', 'technical',
        !clientError && (status < 400 || status >= 500) && (!view || !size));
      if (response.ok) return;
      const data = body.trimStart().startsWith('{') ? parse(body) : undefined;
      if (status >= 500) {
        const transient = !view || (status === 503 && (!body.trim() || outageMessage(body) || unavailable(data)));
        throw videoError(http + '.', 'technical', !clientError && transient);
      }
      const result = data?.result;
      const fields = data ? providerFields([data, result, result?.structuredContent],
        Array.isArray(result?.content) ? result.content : []) : providerFields([], [{ type: 'text', text: body }]);
      throw providerError(fields, http, false, (status === 404 || status === 410) && expiry(data));
    }
    return body;
  }

  const post = (endpoint, body, active, view) => request(`${API}/${endpoint}`, {
    method: 'POST', headers, body: JSON.stringify(body), signal: active,
  }, view);

  async function retry(work) {
    for (let attempt = 0; ; attempt++) {
      try { return await work(); }
      catch (error) {
        if (signal?.aborted || attempt >= 2 || !diagnostics.get(error)?.transient) throw error;
        await limited('retry', null, async active => {
          await timers.setTimeout(250 * 2 ** attempt, undefined, { signal: active });
          await beforeRetry?.();
        });
      }
    }
  }

  const call = (name, args, decode, timeout = RETRY_BUDGET) => limited(name, timeout, async active => {
    const rpc = { jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: `video_understanding.${name}`, arguments: args } };
    const view = name === 'video_view';
    const deadline = performance.now() + RETRY_BUDGET;
    let remaining = RETRY_BUDGET, maxRetries = 5;
    for (let attempt = 0; ; attempt++) {
      let result, delay;
      try {
        result = rpcResult(await post('ps/mcp', rpc, active, view), view);
      } catch (error) {
        // No verifier means no permission to resend. Never retry a decoder or the verifier itself.
        if (!view || !beforeRetry || active.aborted || attempt >= 2 || !diagnostics.get(error)?.transient) throw error;
        delay = 2000 * 2 ** attempt;
        if (performance.now() + delay >= deadline) throw error;
        maxRetries = 2;
      }
      if (result) {
        if (!result.isError) return decode(result);
        const seconds = result.structuredContent.retry_after_seconds;
        delay = Number.isFinite(seconds) ? Math.ceil(seconds * 1000) : 0;
        check(attempt < maxRetries && delay > 0 && delay <= remaining,
          `MCP RATE_LIMITED: rate limit exceeded (retries ${attempt}/${maxRetries}, maximum 60s total wait, valid delay required).`);
      }
      remaining -= delay;
      await timers.setTimeout(delay, undefined, { signal: active });
      active.throwIfAborted();
      await beforeRetry?.();
      if (view && beforeRetry && performance.now() >= deadline) {
        throw videoError('request timed out.', 'technical');
      }
    }
  });

  async function finalize(fileId) {
    return limited('upload finalization', 90_000, async active => {
      for (let delay = 250; ; delay = Math.min(delay * 2, 2000)) {
        let body;
        try { body = await post(`files/${fileId}/uploaded`, {}, active); }
        catch (error) {
          if (!diagnostics.get(error)?.transient) throw error;
        }
        if (body !== undefined) {
          const response = parse(body);
          check(record(response));
          checkAccess(providerFields([response]), response);
          if (response.status === 'success') return storageUrl(response.download_url, token);
          check(response.status === 'retry', 'OpenAI did not accept the uploaded video.');
        }
        await timers.setTimeout(delay, undefined, { signal: active });
        await beforeRetry?.();
      }
    });
  }

  async function resume(state) {
    check(record(state) && state.stage === 'uploaded' && identifier(state.fileId) && Object.keys(state).length === 2,
      'Invalid video upload checkpoint.');
    // A signed URL is short-lived. Derive it anew on every resume, never persist it.
    const path = { file_id: state.fileId, download_url: await finalize(state.fileId) };
    await beforeMetadata?.();
    return retry(() => call('get_metadata', { path }, result => {
      const ref = result.structuredContent?.source_ref;
      check(safe(ref), 'OpenAI did not return a valid video source_ref.');
      // Unlike video pages, metadata has no legal free text or media blocks.
      check(result.content.every(item => item.type === 'text' && item.text.trimStart().startsWith('{')),
        'Unresolved video metadata; stop, do not retry.');
      return ref;
    }));
  }

  return {
    resume,
    async upload(file, approved, tryReuse) {
      const pending = await limited('upload', null, active => localVideo(file, approved, async (handle, stat, ext, head) => {
        const { size } = stat;
        const { body, sha256 } = await snapshot(handle, stat, head, active);
        // Keep this handle and the exact hashed bytes alive through a stale hit.
        if (tryReuse && process.platform === 'win32') {
          const reused = await tryReuse(sha256());
          if (reused) return reused;
        }
        await beforeUpload?.();
        await checkUnchanged(handle, stat);
        const created = await limited('file creation', 30_000, async signal =>
          parse(await post('files', { file_name: `video${ext}`, file_size: size, use_case: 'codex' }, signal)));
        checkAccess(providerFields([created]), created);
        check(record(created) && identifier(created.file_id));
        const url = storageUrl(created.upload_url, token);
        const putHeaders = storageHeaders(created.upload_headers, size);
        await beforeUpload?.();
        await checkUnchanged(handle, stat);
        await retry(() => limited('upload', putTimeout(size), signal =>
          request(url, { method: 'PUT', headers: putHeaders, body: body(), duplex: 'half', signal })));
        const uploaded = { stage: 'uploaded', fileId: created.file_id };
        await checkpoint?.(uploaded);
        return uploaded;
      }));
      return pending.stage === 'ready' ? pending.ref : resume(pending);
    },
    async view(args) {
      const window = viewArgs(args, safe);
      // Even a success can contain diagnostics or a serialized cursor echoing the private ref.
      const ref = window.source_ref;
      const encoded = encodeURIComponent(ref);
      const publicText = text => safe(text) && !text.includes(ref) && !text.includes(encoded)
        && !/(?:sediment:(?:\\?\/){2}|data:(?:image|audio|video)\/)/i.test(text);
      // A retry-enabled view shares one deadline across requests, verification and backoff.
      return call('video_view', window, result => page(result.content, publicText), beforeRetry ? RETRY_BUDGET : 120_000);
    },
  };
}

module.exports = { login, createClient, diagnostic, errorKind, sourceExpired, check, putTimeout, MAX_BYTES, MAX_PAGE_BYTES };
