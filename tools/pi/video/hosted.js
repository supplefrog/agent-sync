'use strict';

// Adapted from 2h2d-co/pi-openai-codex-compat (MIT), 6f9f28098bd7200706e7c01cd9361099d281f88e:
// video-view-client.ts and codex-transport/codex-transport-request-headers.ts.
const { createHmac, randomBytes } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');
const { frameLabel, audioLabel } = require('./media.js');

const API = 'https://chatgpt.com/backend-api';
const MAX_BYTES = 512 * 1024 * 1024;
const MAX_PAGE_BYTES = 16 * 1024 * 1024;
const record = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const identifier = v => typeof v === 'string' && /^[a-zA-Z0-9_-]+$/.test(v);

// Only messages constructed here are safe for a transcript. Never read a caught object's fields.
const diagnostics = new WeakMap();
function videoError(message, outage = false) {
  const error = new Error(message);
  diagnostics.set(error, { message, outage });
  return error;
}
function diagnostic(error) {
  return diagnostics.get(error)?.message ?? 'OpenAI video request failed.';
}
function pageOutage(error) {
  return diagnostics.get(error)?.outage === true;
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
    return await use(handle, stat, ext);
  } finally {
    await handle.close();
  }
}

function parse(text) {
  // JSON.parse silently keeps the last duplicate. Count unescaped key terminators
  // in valid JSON and compare to surviving object members, including nested objects.
  let parsed, members = 0;
  try {
    parsed = JSON.parse(text, (_, value) => {
      if (record(value)) members += Object.keys(value).length;
      return value;
    });
  } catch { throw videoError('Invalid JSON from OpenAI Video Understanding.'); }
  let inside = false;
  for (const token of text.matchAll(/\\.|"(\s*:)?/g)) {
    if (token[0][0] !== '"') continue;
    if (inside && token[1]) members--;
    inside = !inside;
  }
  check(members === 0, 'Ambiguous video response; do not retry.');
  return parsed;
}

// Classify provider text, never quote it. Key unknown fingerprints per process so they
// distinguish repeated failures without publishing a stable hash of potentially private data.
const fingerprintKey = randomBytes(32);
const knownCodes = new Set([
  'RATE_LIMITED', 'INVALID_ARGUMENT', 'INVALID_REQUEST', 'INVALID_PARAMS', 'INVALID_TIME_RANGE', 'OUT_OF_RANGE',
  'INVALID_SOURCE_REF', 'SOURCE_NOT_FOUND', 'SOURCE_EXPIRED', 'INVALID_CURSOR', 'NOT_FOUND',
  'UNSUPPORTED_FORMAT', 'INVALID_VIDEO', 'DECODE_ERROR', 'TIMEOUT', 'INTERNAL_ERROR', 'UNAVAILABLE',
  'PERMISSION_DENIED', 'UNAUTHORIZED', 'FORBIDDEN', 'CONTENT_POLICY_VIOLATION', 'POLICY_VIOLATION',
]);
const restrictions = [
  [/\b(polic(?:y|ies)|violat(?:e[sd]?|ing|ions?)|safety|moderation|content ?filter(?:ed)?|unsafe|blocked|refused|refusal)\b/i, 'policy or safety restriction; do not retry'],
  [/\b(denied|forbidden|unauthori[sz]ed|not (?:allowed|permitted|authorized)|restricted|disallowed|(?:access|permission)denied|(?:do not|don['’]t) have (?:sufficient )?(?:permissions?|access)|no (?:permission|access)|(?:http)?40[13])\b/i, 'access denied; do not retry'],
];
const categories = [
  [/\b(expired|not found|no such (?:file|source))\b/i, 'source missing or expired'],
  [/\b(decode|decoding|codec|unsupported (?:format|video|media)|invalid video)\b/i, 'media format or decoding error'],
  [/\b(too (?:large|long|many frames)|(?:frame|size|duration) limit|exceeds? (?:the )?(?:maximum|limit))\b/i, 'size or duration limit'],
  [/\b(timeout|timed out|deadline exceeded)\b/i, 'request timed out'],
  [/\b(rate limit(?:ed| exceeded)?|too many requests|429)\b/i, 'unconfirmed rate limit; do not retry'],
  [/\b(internal (?:server )?error|unavailable|overloaded)\b/i, 'service failure'],
  [/\b(invalid (?:arguments?|request|params?|parameters?|cursor|source ref|time range|fps|resolution)|out of (?:range|bounds))\b/i, 'invalid request or range'],
];

// Diagnostic codes can establish denial, but are not evidence about its cause.
// Keep the unnormalized fields private, solely for a keyed, process-local fingerprint.
function providerFields(info, content, envelope) {
  const fields = [], codes = [];
  // A JSON text block can mirror structuredContent. Treat the two identically:
  // durations, dimensions, cursors and false flags must never be read as prose.
  const records = [info, envelope];
  for (const item of content) {
    if (item?.type !== 'text' || typeof item.text !== 'string' || frameLabel.test(item.text) || audioLabel.test(item.text)) continue;
    const value = item.text.trimStart();
    if (value.startsWith('{')) {
      const data = parse(value);
      check(record(data));
      records.push(data);
    } else fields.push(value);
  }
  const layers = records.flatMap(data => [data, data?.data]).filter(record);
  function withoutCodes(key, value) {
    if (key !== 'code' && key !== 'error_code') return value;
    codes.push(value);
    return undefined;
  }
  for (const data of layers) {
    if (data.policy_denied || data.blocked || data.refusal) codes.push('policy');
    if (data.access_denied) codes.push('access denied');
    codes.push(data.code, data.error_code);
    for (const key of ['status', 'status_code', 'http_status', 'warning', 'warnings', 'notice', 'notices',
      'audio_status', 'message', 'error_message', 'error', 'errors', 'detail', 'details',
      'reason', 'finish_reason', 'type', 'category', 'subcode', 'description', 'cause']) {
      const value = data[key];
      if (value && typeof value === 'object') fields.push(JSON.stringify(value, withoutCodes));
      else if (typeof value === 'string' || value === 401 || value === 403) fields.push(value);
    }
  }
  const message = fields.join('\n');
  const raw = JSON.stringify(codes) + '\n' + message;
  const all = raw.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]/g, ' ');
  return { layers, raw, text: message.replace(/[_-]/g, ' '), restriction: restrictions.find(([pattern]) => pattern.test(all))?.[1] };
}

function providerError(info, content = [], layer = 'MCP', envelope) {
  const code = info?.error_code ?? info?.data?.error_code ?? envelope?.error_code ?? info?.code;
  const { raw, text, restriction } = providerFields(info, content, envelope);
  const label = knownCodes.has(code) ? code : undefined;
  const category = restriction ?? (label === 'RATE_LIMITED' ? 'unconfirmed rate limit; do not retry'
    : categories.find(([pattern]) => pattern.test(text))?.[1]);
  const generic = !label || ['INVALID_ARGUMENT', 'INVALID_REQUEST', 'INVALID_PARAMS', 'INTERNAL_ERROR'].includes(label);
  let detail = [label, category].filter(Boolean).join(': ');
  if (generic && (!category || category === 'invalid request or range')) {
    const id = createHmac('sha256', fingerprintKey).update(raw).digest('hex').slice(0, 12);
    detail = (category ? detail : [label, 'unrecognized error'].filter(Boolean).join(': ')) + ' #' + id;
  }
  if (generic && !category) detail += '; possible restriction, do not retry';
  return videoError(`${layer} ${detail}.`);
}

// Only diagnostic fields gate continuation. Numeric times, sizes and opaque cursors
// are never status codes. An upload finalization retry is not a successful page.
const successStatus = /^(?:2\d\d|ok|success|succeeded|ready|complete|completed|uploaded|processed)$/i;
const successFields = new Map([
  ['status', successStatus], ['code', successStatus], ['statuscode', /^2\d\d$/],
  ['httpstatus', /^2\d\d$/], ['httpstatuscode', /^2\d\d$/],
  ['audiostatus', /^(?:not_requested|present|pending|missing|absent|partial|no_audio)$/],
  ['finishreason', /^(?:stop|complete|completed)$/],
]);
const diagnosticField = /(?:status|statuscode|warnings?|notices?|messages?|reason|details?|description|cause|subcode|errors?|errorcode|diagnostics?|alerts?)$/;
function checkAccess(info, content = [], envelope, finalizing = false) {
  const { layers, restriction } = providerFields(info, content, envelope);
  check(!restriction, 'Video access or policy restriction; do not retry.');
  const populated = value => value != null && value !== '' && !(Array.isArray(value) && !value.length);
  check(!layers.some(data => populated(data.warning) || populated(data.warnings)),
    'Unresolved video warning; possible restriction, do not retry.');
  if (layers.some(data =>
    ('error_code' in data || 'error' in data || populated(data.errors) ||
      data.error_message || data.isError || knownCodes.has(data.code) || /^(?:error|failed|failure)$/i.test(data.status)))) {
    const error = layers.find(data => data.error_code) ?? info;
    throw providerError(error, content, 'MCP', envelope);
  }
  for (const data of layers) {
    for (const [key, value] of Object.entries(data)) {
      if (!populated(value) || (key === 'isError' && value === false)) continue;
      const name = key.replace(/[_-]/g, '').toLowerCase();
      if (finalizing && data === info && key === 'status' && value === 'retry') continue;
      if (value !== false && /^(?:access|permission|policy|content|safety|is)?(?:denied|blocked|restricted|refused|refusal|violation|ratelimited)$/.test(name)) {
        throw videoError('Video access or policy restriction; do not retry.');
      }
      const allowed = successFields.get(name);
      if (allowed) check((typeof value === 'string' || typeof value === 'number') && allowed.test(value),
        'Unresolved video status; possible restriction, do not retry.');
      else if (diagnosticField.test(name)) throw videoError('Unresolved video message; possible restriction, do not retry.');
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

// The sessionless MCP endpoint responds with JSON or one JSON-RPC reply via SSE.
function rpcResult(body) {
  const json = body.trimStart().startsWith('{');
  if (!json) check(body.split(/\r?\n/).every(line =>
    !line || line.startsWith(':') || line.startsWith('data:') || /^event: ?message$/.test(line)),
    'Ambiguous video event; do not retry.');
  const messages = json ? [body] : body.split(/\r?\n\r?\n/).map(event =>
    event.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5)).join('\n')
  ).filter(Boolean);
  check(messages.length === 1);
  const rpc = parse(messages[0]);
  check(record(rpc) && rpc.jsonrpc === '2.0' && rpc.id === 1, 'OpenAI rejected the video request.');
  if ('error' in rpc) {
    const code = rpc.error?.code;
    const standard = Number.isInteger(code) && (code === -32700 || (code >= -32603 && code <= -32600)
      || (code >= -32099 && code <= -32000));
    throw providerError(rpc.error, [], standard ? `JSON-RPC ${code}` : 'JSON-RPC', rpc);
  }
  checkAccess(rpc);
  const { result } = rpc;
  check(record(result));
  const { content, structuredContent: info, isError } = result;
  if (!Array.isArray(content) || 'error' in result || (isError !== undefined && typeof isError !== 'boolean')
    || (info != null && !record(info)) || (isError && Object.keys(rpc).length !== 3)) {
    throw providerError(info, Array.isArray(content) ? content : [], 'MCP', result);
  }
  // Only an otherwise empty service outage may preserve validated earlier pages.
  const code = info?.error_code;
  if (isError && (code === 'TIMEOUT' || code === 'UNAVAILABLE') && !content.length
    && Object.keys(result).length === 3 && Object.keys(info).length === 1) throw videoError(`MCP ${code}.`, true);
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

function page(content, safe) {
  check(content[0]?.type === 'text' && typeof content[0].text === 'string');
  if (!content[0].text.trimStart().startsWith('{')) throw providerError(undefined, content);
  const metadata = parse(content[0].text);
  check(record(metadata));
  const body = content.slice(1);
  if ('error' in metadata || 'error_code' in metadata) throw providerError(metadata, body);
  checkAccess(metadata, body);
  check(body.every(item => item?.type !== 'text' || frameLabel.test(item.text) || audioLabel.test(item.text)),
    'Unrecognized video page text; possible restriction, do not retry.');
  check(safe(JSON.stringify(metadata)));
  return content.map(item => {
    check(record(item));
    const { type, text, data, mimeType } = item;
    if (type === 'text') {
      check(safe(text));
      return { type, text };
    }
    check((type === 'image' || type === 'audio') && safe(mimeType)
      && mimeType.startsWith(`${type}/`) && /^[a-z]+\/[\w.-]+$/.test(mimeType)
      && typeof data === 'string' && data.length > 0 && data.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(data));
    return { type, data, mimeType };
  });
}

// A held file descriptor prevents pathname substitution but not concurrent writes.
async function snapshot(handle, stat, signal) {
  const bytes = Buffer.alloc(stat.size);
  for (let i = 0; i < bytes.length;) {
    signal.throwIfAborted();
    const { bytesRead } = await handle.read(bytes, i, Math.min(1024 * 1024, bytes.length - i), i);
    check(bytesRead > 0, 'The video changed before upload.');
    i += bytesRead;
  }
  const now = await handle.stat();
  check(now.size === stat.size && now.mtimeMs === stat.mtimeMs && now.ctimeMs === stat.ctimeMs,
    'The video changed before upload.');
  // Stream slices of the snapshot so fetch doesn't copy another file-sized buffer.
  return (async function* () {
    for (let i = 0; i < bytes.length; i += 65536) yield bytes.subarray(i, i + 65536);
  })();
}

function createClient({ token, signal, beforeRetry, fetch: send = globalThis.fetch }) {
  const { account } = login(token);
  const safe = s => typeof s === 'string' && s.trim() && !s.includes(token) && !/https?:|[?&]sig=/i.test(s);
  const headers = new Headers({
    authorization: `Bearer ${token}`, 'chatgpt-account-id': account, originator: 'pi',
    'user-agent': `pi (${os.platform()} ${os.release()}; ${os.arch()})`,
    accept: 'application/json, text/event-stream', 'content-type': 'application/json',
  });

  // Fetch exceptions, abort reasons, HTTP bodies and service messages can all contain secrets.
  async function limited(stage, ms, work) {
    const timeout = AbortSignal.timeout(ms);
    const active = signal ? AbortSignal.any([signal, timeout]) : timeout;
    try {
      active.throwIfAborted();
      const value = await work(active);
      active.throwIfAborted();
      return value;
    } catch (error) {
      if (signal?.aborted) throw new DOMException('Video request cancelled.', 'AbortError');
      const failure = diagnostics.get(error);
      const detail = timeout.aborted ? 'request timed out.' : failure?.message ?? 'unexpected request failure.';
      throw videoError(`OpenAI ${stage} failed: ${detail}`, stage === 'video_view' && !timeout.aborted && failure?.outage);
    }
  }

  async function request(url, init) {
    init.signal.throwIfAborted();
    const response = await send(url, { ...init, redirect: 'error', credentials: 'omit' });
    if (init.method === 'PUT' || !response.ok) await response.body?.cancel();
    const status = response.status;
    const http = Number.isInteger(status) && status >= 100 && status <= 599 ? `HTTP ${status}` : 'invalid HTTP status';
    const denied = status === 401 || status === 403 ? '; access denied, do not retry' : '';
    check(response.ok && !response.redirected, `${init.method} ${http}${denied}.`);
    if (init.method === 'PUT') return;
    // Limit decoded bytes as they arrive, even with compression or no Content-Length.
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body) {
      size += chunk.length;
      check(size <= MAX_PAGE_BYTES, 'Response exceeds 16 MiB. Use a shorter window or lower resolution.');
      chunks.push(chunk);
    }
    return Buffer.concat(chunks, size).toString('utf8');
  }

  const post = (endpoint, body, active) => request(`${API}/${endpoint}`, {
    method: 'POST', headers, body: JSON.stringify(body), signal: active,
  });

  const call = (name, args, decode) => limited(name, 120_000, async active => {
    const rpc = { jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: `video_understanding.${name}`, arguments: args } };
    let remaining = 60_000;
    for (let attempt = 0; ; attempt++) {
      const result = rpcResult(await post('ps/mcp', rpc, active));
      const info = result.structuredContent;
      if (!result.isError && (!info || (!('error_code' in info) && !('error' in info)))) {
        checkAccess(info, result.content, result);
        return decode(result);
      }
      if (!result.isError || !throttle(result)) throw providerError(info, result.content, 'MCP', result);
      const seconds = info.retry_after_seconds;
      const delay = Number.isFinite(seconds) ? Math.ceil(seconds * 1000) : 0;
      check(attempt < 5 && delay > 0 && delay <= remaining,
        `MCP RATE_LIMITED: rate limit exceeded (retries ${attempt}/5, maximum 60s total wait, valid delay required).`);
      remaining -= delay;
      await wait(delay, undefined, { signal: active });
      await beforeRetry?.();
    }
  });

  return {
    async upload(file, approved) {
      const fileId = await limited('upload', 300_000, active => localVideo(file, approved, async (handle, stat, ext) => {
        const { size } = stat;
        const created = parse(await post('files', { file_name: `video${ext}`, file_size: size, use_case: 'codex' }, active));
        checkAccess(created);
        check(record(created) && identifier(created.file_id));
        const url = storageUrl(created.upload_url, token);
        const putHeaders = storageHeaders(created.upload_headers, size);
        const body = await snapshot(handle, stat, active);
        await request(url, { method: 'PUT', headers: putHeaders, body, duplex: 'half', signal: active });
        return created.file_id;
      }));
      const download = await limited('upload finalization', 30_000, async active => {
        for (;;) {
          const response = parse(await post(`files/${fileId}/uploaded`, {}, active));
          checkAccess(response, [], undefined, true);
          check(record(response));
          if (response.status === 'success') return storageUrl(response.download_url, token);
          check(response.status === 'retry' && !('error_code' in response), 'OpenAI did not accept the uploaded video.');
          await wait(250, undefined, { signal: active });
        }
      });
      return call('get_metadata', { path: { file_id: fileId, download_url: download } }, result => {
        const ref = result.structuredContent?.source_ref;
        check(safe(ref), 'OpenAI did not return a valid video source_ref.');
        // checkAccess has inspected the structured fields in every JSON mirror.
        // Unlike video pages, metadata has no legal free text or media blocks.
        check(result.content.every(item => item?.type === 'text' && typeof item.text === 'string'
          && item.text.trimStart().startsWith('{')),
          'Unresolved video metadata; possible restriction, do not retry.');
        return ref;
      });
    },
    async view(args) {
      const window = viewArgs(args, safe);
      // Even a success can contain diagnostics or a serialized cursor echoing the private ref.
      const ref = window.source_ref;
      const encoded = encodeURIComponent(ref);
      const publicText = text => safe(text) && !text.includes(ref) && !text.includes(encoded)
        && !/(?:sediment:(?:\\?\/){2}|data:(?:image|audio|video)\/)/i.test(text);
      return call('video_view', window, result => page(result.content, publicText));
    },
  };
}

module.exports = { login, createClient, diagnostic, pageOutage, check, MAX_BYTES, MAX_PAGE_BYTES };
