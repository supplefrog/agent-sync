'use strict';

// Adapted from 2h2d-co/pi-openai-codex-compat (MIT), 6f9f28098bd7200706e7c01cd9361099d281f88e:
// video-view-client.ts and codex-transport/codex-transport-request-headers.ts.
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');

const API = 'https://chatgpt.com/backend-api';
const MAX_BYTES = 512 * 1024 * 1024;
const record = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const identifier = v => typeof v === 'string' && /^[a-zA-Z0-9_-]+$/.test(v);
class VideoError extends Error {}
function check(ok, message = 'Invalid response from OpenAI Video Understanding.') {
  if (!ok) throw new VideoError(message);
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
  throw new VideoError('A current OpenAI Codex ChatGPT login is required.');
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
  try { return JSON.parse(text); } catch { throw new VideoError('Invalid JSON from OpenAI Video Understanding.'); }
}

// The sessionless MCP endpoint responds with JSON or one JSON-RPC reply via SSE.
function rpcResult(body) {
  const messages = body.trimStart().startsWith('{') ? [body] : body.split(/\r?\n\r?\n/).map(event =>
    event.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5)).join('\n')
  ).filter(Boolean);
  check(messages.length === 1);
  const rpc = parse(messages[0]);
  check(record(rpc) && rpc.jsonrpc === '2.0' && rpc.id === 1 && !('error' in rpc), 'OpenAI rejected the video request.');
  const { result } = rpc;
  check(record(result) && Array.isArray(result.content) && !('error' in result)
    && (result.isError === undefined || typeof result.isError === 'boolean')
    && (result.structuredContent == null || record(result.structuredContent)));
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
  const metadata = parse(content[0].text);
  check(record(metadata) && !('error' in metadata) && !('error_code' in metadata) && safe(JSON.stringify(metadata)));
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

function createClient({ token, signal, fetch: send = globalThis.fetch }) {
  const { account } = login(token);
  const safe = s => typeof s === 'string' && s.trim() && !s.includes(token) && !/https?:|[?&]sig=/i.test(s);
  const headers = new Headers({
    authorization: `Bearer ${token}`, 'chatgpt-account-id': account, originator: 'pi',
    'user-agent': `pi (${os.platform()} ${os.release()}; ${os.arch()})`,
    accept: 'application/json, text/event-stream', 'content-type': 'application/json',
  });

  // Fetch exceptions, abort reasons, HTTP bodies and service messages can all contain secrets.
  async function limited(ms, work) {
    const timeout = AbortSignal.timeout(ms);
    const active = signal ? AbortSignal.any([signal, timeout]) : timeout;
    try {
      active.throwIfAborted();
      const value = await work(active);
      active.throwIfAborted();
      return value;
    } catch (error) {
      if (signal?.aborted) throw new DOMException('Video request cancelled.', 'AbortError');
      if (timeout.aborted) throw new VideoError('OpenAI video request timed out.');
      if (error instanceof VideoError) throw error;
      throw new VideoError('OpenAI video request failed.');
    }
  }

  async function request(url, init) {
    init.signal.throwIfAborted();
    const response = await send(url, { ...init, redirect: 'error', credentials: 'omit' });
    if (init.method === 'PUT' || !response.ok) await response.body?.cancel();
    check(response.ok && !response.redirected, `OpenAI video ${init.method} failed (HTTP ${response.status}).`);
    if (init.method !== 'PUT') return response.text();
  }

  const post = (endpoint, body, active) => request(`${API}/${endpoint}`, {
    method: 'POST', headers, body: JSON.stringify(body), signal: active,
  });

  const call = (name, args) => limited(120_000, async active => {
    const rpc = { jsonrpc: '2.0', id: 1, method: 'tools/call',
      params: { name: `video_understanding.${name}`, arguments: args } };
    let remaining = 60_000;
    for (let attempt = 0; ; attempt++) {
      const result = rpcResult(await post('ps/mcp', rpc, active));
      const info = result.structuredContent;
      if (!result.isError) {
        check(!info || (!('error_code' in info) && !('error' in info)));
        return result;
      }
      check(info?.error_code === 'RATE_LIMITED', `OpenAI ${name} failed.`);
      const seconds = info.retry_after_seconds;
      const delay = Math.ceil(seconds * 1000);
      check(attempt < 5 && Number.isFinite(seconds) && delay > 0 && delay <= remaining, 'OpenAI video rate limit exceeded.');
      remaining -= delay;
      await wait(delay, undefined, { signal: active });
    }
  });

  return {
    async upload(file, approved) {
      const fileId = await limited(300_000, active => localVideo(file, approved, async (handle, stat, ext) => {
        const { size } = stat;
        const created = parse(await post('files', { file_name: `video${ext}`, file_size: size, use_case: 'codex' }, active));
        check(record(created) && !('error' in created) && identifier(created.file_id));
        const url = storageUrl(created.upload_url, token);
        const putHeaders = storageHeaders(created.upload_headers, size);
        const body = await snapshot(handle, stat, active);
        await request(url, { method: 'PUT', headers: putHeaders, body, duplex: 'half', signal: active });
        return created.file_id;
      }));
      const download = await limited(30_000, async active => {
        for (;;) {
          const response = parse(await post(`files/${fileId}/uploaded`, {}, active));
          check(record(response) && !('error' in response));
          if (response.status === 'success') return storageUrl(response.download_url, token);
          check(response.status === 'retry', 'OpenAI did not accept the uploaded video.');
          await wait(250, undefined, { signal: active });
        }
      });
      const result = await call('get_metadata', { path: { file_id: fileId, download_url: download } });
      const ref = result.structuredContent?.source_ref;
      check(safe(ref), 'OpenAI did not return a valid video source_ref.');
      return ref;
    },
    async view(args) {
      const result = await call('video_view', viewArgs(args, safe));
      return page(result.content, safe);
    },
  };
}

module.exports = { login, createClient };
