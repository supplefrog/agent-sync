'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { join } = require('node:path');
const { createClient } = require('../tools/pi/video/hosted.js');

const api = 'https://chatgpt.com/backend-api';
const claims = { sub: 'fixture', 'https://api.openai.com/auth': {
  chatgpt_account_id: 'test-account', chatgpt_user_id: 'user-A',
} };
const token = `test.${Buffer.from(JSON.stringify(claims)).toString('base64url')}.signature`;
const put = 'https://sdmntprregion1.oaiusercontent.com/file_test?sig=private-upload';
const download = 'https://files.oaiusercontent.com/file_test?sig=private-download';
const created = { file_id: 'file_test', upload_url: put, upload_headers: { 'X-MS-Version': '2020-04-08' } };
const success = { status: 'success', download_url: download };
const source_ref = 'sediment://file_test';
const args = { source_ref, start: 0, end: 1, fps: 0.5, resolution: 360, modalities: ['frames', 'audio'], cursor: 'page2' };
const content = [
  { type: 'text', text: JSON.stringify({ frame_count: 1, window_seconds: [0, 1], next_cursor: null }) },
  { type: 'text', text: 'Frame at 0 seconds.' }, { type: 'image', data: 'AAAA', mimeType: 'image/png' },
  { type: 'text', text: 'Audio [0.000s, 1.000s]' }, { type: 'audio', data: 'AQI=', mimeType: 'audio/wav' },
];
const rpc = result => ({ jsonrpc: '2.0', id: 1, result });
const metadata = rpc({ content: [], structuredContent: { source_ref } });
const stored = () => new Response(null, { status: 201 });
const mp4 = Buffer.from('000000186674797069736f6d0000020069736f6d6d703432', 'hex');
const webm = Buffer.from('1a45dfa3874282847765626d', 'hex');

async function clip(t, name = 'private-name.MP4', bytes = mp4) {
  const dir = await fs.mkdtemp(join(tmpdir(), 'pi-video-test-'));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  const file = join(dir, name);
  await fs.writeFile(file, bytes);
  return file;
}

function mock(replies, signal) {
  const requests = [];
  const client = createClient({ token, signal, async fetch(url, init) {
    const body = init.method === 'PUT' ? Buffer.from(await new Response(init.body).arrayBuffer()) : JSON.parse(init.body);
    requests.push({ ...init, url, body });
    const reply = replies.shift();
    if (typeof reply === 'function') return reply(init);
    return reply instanceof Response ? reply : Response.json(reply);
  } });
  return { client, requests };
}

function privateError(error) {
  assert.ok(error instanceof Error);
  assert.equal(error.cause, undefined);
  assert.ok(!error.stack.includes(token));
  assert.doesNotMatch(error.stack, /private-|oaiusercontent|test-account|sig=/i);
  return true;
}

test('Codex upload, finalize retry, metadata via JSON, then ordered text/image/audio via SSE', async t => {
  const file = await clip(t);
  const sse = new Response(`: heartbeat\r\n\r\nevent: message\r\ndata: ${JSON.stringify(rpc({ content, isError: false, structuredContent: null }))}\r\n\r\n`);
  const { client, requests } = mock([created, stored(), { status: 'retry' }, success, metadata, sse]);
  assert.equal(await client.upload(file), source_ref);
  assert.deepEqual(await client.view(args), content);
  assert.deepEqual(requests.map(r => r.url), [`${api}/files`, put, `${api}/files/file_test/uploaded`,
    `${api}/files/file_test/uploaded`, `${api}/ps/mcp`, `${api}/ps/mcp`]);
  for (const req of requests) {
    assert.equal(req.redirect, 'error');
    assert.equal(req.credentials, 'omit');
    assert.ok(req.signal instanceof AbortSignal);
    if (req.url !== put) {
      assert.equal(req.method, 'POST');
      assert.equal(req.headers.get('authorization'), `Bearer ${token}`);
      assert.equal(req.headers.get('chatgpt-account-id'), 'test-account');
      assert.equal(req.headers.get('originator'), 'pi');
    }
  }
  assert.deepEqual(requests[0].body, { file_name: 'video.mp4', file_size: mp4.length, use_case: 'codex' });
  assert.equal(requests[1].method, 'PUT');
  assert.deepEqual(requests[1].body, mp4);
  assert.deepEqual(Object.fromEntries(requests[1].headers), {
    'content-length': String(mp4.length), 'x-ms-blob-type': 'BlockBlob', 'x-ms-version': '2020-04-08',
  });
  assert.deepEqual(requests[4].body.params, {
    name: 'video_understanding.get_metadata', arguments: { path: { file_id: 'file_test', download_url: download } },
  });
  assert.deepEqual(requests[5].body, { jsonrpc: '2.0', id: 1, method: 'tools/call',
    params: { name: 'video_understanding.video_view', arguments: args } });
});

test('valid alternative: WebM, metadata-only page and no optional arguments', async t => {
  const file = await clip(t, 'other.webm', webm);
  const page = [{ type: 'text', text: '{"duration_seconds":4}' }];
  const { client, requests } = mock([{ ...created, upload_headers: { 'Content-Type': 'video/webm' } }, stored(),
    success, metadata, rpc({ content: page })]);
  const ref = await client.upload(file);
  assert.deepEqual(requests[1].body, webm);
  assert.deepEqual(await client.view({ source_ref: ref, modalities: [] }), page);
  assert.deepEqual(requests.at(-1).body.params.arguments, { source_ref, modalities: [] });
});

test('no API keys, malformed JWTs or invalid arguments reach fetch', async () => {
  for (const value of ['', 'sk-secret', 'token.e30.signature', 'broken.!.token', `${token}\r\n`]) {
    assert.throws(() => createClient({ token: value, fetch: assert.fail }), /ChatGPT login/);
  }
  const { client, requests } = mock([]);
  for (const bad of [{ source_ref: download }, { source_ref: '' }, { fps: NaN }, { resolution: 0 }, { end: 0 },
    { start: -1 }, { cursor: 23 }, { modalities: ['path'] }, { modalities: undefined }]) {
    await assert.rejects(client.view({ ...args, ...bad }), /arguments/);
  }
  assert.equal(requests.length, 0);
});

test('rejects nonlocal paths, directories, empty files, wrong extensions and magic before any POST', async t => {
  const { client, requests } = mock([]);
  const dir = `${await clip(t)}.mp4`;
  await fs.mkdir(dir);
  for (const file of ['relative.mp4', '\\\\server\\share\\video.mp4', '//server/share/video.mp4', dir,
    await clip(t, 'zero.mp4', ''), await clip(t, 'wrong.mov'), await clip(t, 'fake.mp4', webm),
    await clip(t, 'fake.webm', Buffer.from('1a45dfa30000000000000000', 'hex')),
    await clip(t, 'fake.mp4', Buffer.from('00000010667479706176696600000000', 'hex'))]) {
    await assert.rejects(client.upload(file), /local|video|MP4|512 MiB/);
  }
  assert.equal(requests.length, 0);
});

test('rejects oversized regular files without reading or transmitting the body', async t => {
  const file = await clip(t);
  const { client, requests } = mock([]);
  const handle = await fs.open(file, 'r');
  const stat = await handle.stat();
  t.mock.method(handle, 'stat', async () => ({ ...stat, size: 512 * 1024 * 1024 + 1 }));
  t.mock.method(fs, 'open', async () => handle);
  await assert.rejects(client.upload(file), /512 MiB/);
  assert.equal(requests.length, 0);
});

test('rejects file changes between the magic check and PUT', async t => {
  const file = await clip(t);
  const { client, requests } = mock([async () => {
    await fs.writeFile(file, 'not the checked bytes');
    return Response.json(created);
  }]);
  await assert.rejects(client.upload(file), /changed/);
  assert.equal(requests.length, 1);
});

test('a write after PUT starts cannot change later chunks', async t => {
  const original = Buffer.concat([mp4, Buffer.alloc(2 * 1024 * 1024, 42)]);
  const file = await clip(t, 'snapshot.mp4', original);
  const received = [];
  const client = createClient({ token, async fetch(url, init) {
    if (init.method !== 'PUT') {
      return Response.json(url.endsWith('/files') ? created : url.endsWith('/uploaded') ? success : metadata);
    }
    for await (const bytes of init.body) {
      received.push(bytes);
      if (received.length === 1) await fs.writeFile(file, Buffer.alloc(original.length, 13));
    }
    return stored();
  } });
  assert.equal(await client.upload(file), source_ref);
  assert.ok(received.length > 1);
  assert.ok(Buffer.concat(received).equals(original));
});

test('rejects forged destinations, header injection and unsafe file IDs before PUT', async t => {
  const file = await clip(t);
  const badUrls = [put.replace('sdmntprregion1', 'other'), put.replace('https:', 'http:'), put.replace('com/', 'com.evil.test/'), put.replace('com/', 'com:444/'),
    put.replace('com/', 'com@evil.test/'), 'https://127.0.0.1/test?sig=private-test', `${put}#fragment`, `${put}&key=${token}`];
  for (const bad of [...badUrls.map(upload_url => ({ upload_url })), { file_id: '..' }, { file_id: 'a/b' },
    ...['Authorization', 'Cookie', 'Host', 'chatgpt-account-id', 'x-ms-version'].map(name => ({ upload_headers: { [name]: token } }))]) {
    const { client, requests } = mock([{ ...created, ...bad }]);
    await assert.rejects(client.upload(file), privateError);
    assert.equal(requests.length, 1);
  }
});

test('redirects, network errors, service failures and signed URL echoes cannot expose credentials', async t => {
  const file = await clip(t);
  const secret = `${put} ${token} ${download}`;
  for (const replies of [[Response.redirect(put)], [created, Response.redirect(download)],
    [created, () => { throw new Error(secret); }], [created, new Response(secret, { status: 403 })],
    [created, stored(), { ...success, download_url: 'https://example.org/private-test' }],
    [created, stored(), success, rpc({ content: [], structuredContent: { source_ref: download } })]]) {
    const { client } = mock(replies);
    await assert.rejects(client.upload(file), privateError);
  }
  for (const reply of [new Response(secret, { status: 429 }), new Response(`{"${secret}`),
    { jsonrpc: '2.0', id: 1, error: { message: secret } }, rpc({ isError: true, content: [{ type: 'text', text: secret }] }),
    rpc({ content: [...content, { type: 'text', text: token }] }), rpc({ content: [{ type: 'text', text: JSON.stringify({ download }) }] })]) {
    await assert.rejects(mock([reply]).client.view(args), privateError);
  }
});

test('fails closed on ambiguous or malformed JSON-RPC, metadata and blocks', async () => {
  const valid = rpc({ content });
  const event = `data: ${JSON.stringify(valid)}\n\n`;
  for (const reply of [new Response(''), new Response(event + event), { ...valid, id: 2 }, { ...valid, jsonrpc: '1.0' },
    { ...valid, error: null }, rpc({ isError: 'false', content }), rpc({ content, structuredContent: { error_code: 'BAD' } }),
    rpc({ content: [] }), rpc({ content: [content[2]] }), rpc({ content: [{ type: 'text', text: 'bad' }] }),
    rpc({ content: [...content, null] }), rpc({ content: [...content, { ...content[2], data: '!!!!' }] }),
    rpc({ content: [...content, { ...content[2], mimeType: 'audio/wav' }] })]) {
    await assert.rejects(mock([reply]).client.view(args), privateError);
  }
});

const rate = seconds => rpc({ isError: true, content: [], structuredContent: { error_code: 'RATE_LIMITED', retry_after_seconds: seconds } });
test('retries only a bounded number of server-specified short waits', async () => {
  const { client, requests } = mock([rate(0.001), rpc({ content })]);
  assert.deepEqual(await client.view(args), content);
  assert.deepEqual(requests[0].body, requests[1].body);
  for (const seconds of [0, 61, -1, '1', 0.001]) {
    const limited = mock(Array(7).fill(rate(seconds)));
    await assert.rejects(limited.client.view(args), /rate limit/);
    assert.equal(limited.requests.length, seconds === 0.001 ? 6 : 1);
  }
});

test('a request timeout interrupts an active fetch and exposes no transport error', async t => {
  const controller = new AbortController();
  const timeout = t.mock.method(AbortSignal, 'timeout', () => controller.signal);
  const { client, requests } = mock([({ signal }) => {
    controller.abort(new Error(put));
    signal.throwIfAborted();
  }]);
  await assert.rejects(client.view(args), e => /timed out/.test(e.message) && privateError(e));
  assert.equal(requests.length, 1);
  assert.deepEqual(timeout.mock.calls[0].arguments, [120_000]);
  assert.equal(requests[0].signal.aborted, true);
});

test('cancels before dispatch and during a rate wait without leaking the abort reason', async () => {
  const controller = new AbortController();
  const { client, requests } = mock([rate(30)], controller.signal);
  const pending = client.view(args);
  setImmediate(() => controller.abort(new Error(put)));
  await assert.rejects(pending, e => e.name === 'AbortError' && privateError(e));
  await assert.rejects(client.view(args), e => e.name === 'AbortError' && privateError(e));
  assert.equal(requests.length, 1);
});
