'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { join } = require('node:path');
const { createClient, diagnostic, errorKind, putTimeout } = require('../tools/pi/video/hosted.js');
const { readWindow, allowance } = require('../tools/pi/video/window.js');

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

function mock(replies, signal, beforeRetry) {
  const requests = [];
  const client = createClient({ token, signal, beforeRetry, async fetch(url, init) {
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
    assert.equal(req.redirect, 'manual');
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

test('native fetch returns a real 302 once without following or retrying the PUT', async t => {
  const file = await clip(t);
  const hits = [];
  const server = require('node:http').createServer((req, res) => {
    hits.push([req.method, req.url]);
    req.resume();
    res.writeHead(302, { Location: '/login' });
    res.end();
  });
  server.listen(0, '127.0.0.1');
  await require('node:events').once(server, 'listening');
  t.after(() => server.close());
  const beforeRetry = t.mock.fn();
  const client = createClient({ token, beforeRetry, fetch(url, init) {
    if (url === put) return fetch('http://127.0.0.1:' + server.address().port + '/put', init);
    return Response.json(created);
  } });
  await rejected(client.upload(file), /redirect.*do not retry/, 'integrity');
  assert.deepEqual(hits, [['PUT', '/put']]);
  assert.equal(beforeRetry.mock.callCount(), 0);
});

test('redirect indicators cancel the body and discard earlier pages', async t => {
  const first = rpc({ content: [{ type: 'text', text: '{"next_cursor":"next"}' }, ...content.slice(1)] });
  for (const change of [{ redirected: true }, { status: 0, type: 'opaqueredirect' }, { status: 304 }]) {
    const cancel = t.mock.fn(async () => {});
    const { client, requests } = mock([first, () => ({ ok: true, status: 200, body: { cancel }, ...change })]);
    await rejected(readWindow(params => client.view({ source_ref, ...params }), 'alias',
      { end: 2, modalities: ['frames', 'audio'] }, allowance()), /redirect/, 'integrity');
    assert.equal(cancel.mock.callCount(), 1);
    assert.equal(requests.length, 2);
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

test('mirrored upload metadata is structured evidence, not a warning or HTTP status', async t => {
  const file = await clip(t);
  const fields = { source_ref, duration_seconds: 403.2, height: 403, blocked: false, policy_denied: false };
  const mirror = extra => rpc({ structuredContent: fields,
    content: [{ type: 'text', text: JSON.stringify({ ...fields, ...extra }) }] });
  const ok = mock([created, stored(), success, mirror({})]);
  assert.equal(await ok.client.upload(file), source_ref);
  assert.equal(ok.requests.length, 4);
  for (const text of ['Warning: HTTP 451 Unavailable For Legal Reasons', 'HTTP 429', 'Unknown message']) {
    const raw = rpc({ structuredContent: fields, content: [...mirror({}).result.content, { type: 'text', text }] });
    for (const reply of [raw, new Response('data: ' + JSON.stringify(raw) + '\n\n')]) {
      const attempt = mock([created, stored(), success, reply]);
      await rejected(attempt.client.upload(file), /do not retry/);
      assert.equal(attempt.requests.length, 4);
    }
  }
  for (const extra of [{ blocked: true }, { status_code: 403 }, { warning: 'unknown' }]) {
    await rejected(mock([created, stored(), success, mirror(extra)]).client.upload(file), /do not retry/);
  }
});

test('even a successful page must not echo the raw hosted reference', async () => {
  const text = text => ({ type: 'text', text });
  for (const page of [
    [text(JSON.stringify({ message: 'Failed to decode ' + source_ref }))],
    [text(JSON.stringify({ nested: { source_ref } }))],
    [text(JSON.stringify({ next_cursor: JSON.stringify({ id: source_ref }) }))],
    [text(JSON.stringify({ next_cursor: encodeURIComponent(source_ref) }))],
    [...content, text('source: ' + source_ref)],
  ]) {
    await assert.rejects(mock([rpc({ content: page })]).client.view(args), error => {
      assert.ok(!error.stack.includes(source_ref));
      return privateError(error);
    });
  }
  assert.deepEqual(await mock([rpc({ content })]).client.view(args), content);
});

test('fails closed on ambiguous or malformed JSON-RPC, metadata and blocks', async () => {
  const valid = rpc({ content });
  const escaped = rpc({ content: [{ type: 'text', text: JSON.stringify({ nested: 'a":b\\' }) }] });
  assert.deepEqual(await mock([escaped]).client.view(args), escaped.result.content);
  const colon = rpc({ content: [{ type: 'text', text: JSON.stringify({ next_cursor: ':p2', extra: ' :x' }) }] });
  assert.deepEqual(await mock([colon]).client.view(args), colon.result.content);
  const event = `data: ${JSON.stringify(valid)}\n\n`;
  for (const reply of [new Response(''), new Response(event + event), { ...valid, id: 2 }, { ...valid, jsonrpc: '1.0' },
    new Response('event: error\n' + event),
    new Response(JSON.stringify(valid).replace('"result":', '"result":{"blocked":true},"result":')),
    rpc({ content: [{ type: 'text', text: '{"blocked":true,"bl\\u006fcked":false}' }] }),
    { ...valid, error: null }, rpc({ isError: 'false', content }), rpc({ content, structuredContent: { error_code: 'BAD' } }),
    rpc({ content: [] }), rpc({ content: [content[2]] }), rpc({ content: [{ type: 'text', text: 'bad' }] }),
    rpc({ content: [...content, null] }), rpc({ content: [...content, { ...content[2], data: '!!!!' }] }),
    rpc({ content: [...content, { ...content[2], mimeType: 'audio/wav' }] })]) {
    await assert.rejects(mock([reply]).client.view(args), privateError);
  }
});

const rate = seconds => rpc({ isError: true, content: [], structuredContent: { error_code: 'RATE_LIMITED', retry_after_seconds: seconds } });
const secret = `OPAQUE_CODE_AA123 ${token} ${download} ${source_ref} C:\\private-name.mp4 sk-test-key`;
const failure = (error_code, text = secret) => rpc({ isError: true,
  structuredContent: { error_code }, content: [{ type: 'text', text }, content[2]] });

async function rejected(request, pattern, kind) {
  let message;
  await assert.rejects(request, error => {
    privateError(error);
    if (kind) assert.equal(errorKind(error), kind);
    message = diagnostic(error);
    assert.equal(message, error.message);
    assert.match(message, pattern);
    assert.doesNotMatch(message, /OPAQUE|file_test|sediment|sk-test-key|AAAA|page2|987654321/i);
    error.message = secret;
    assert.equal(diagnostic(error), message);
    return true;
  });
  return message;
}

test('diagnostic never trusts foreign exceptions, prototypes, getters or causes', () => {
  for (const error of [null, secret, new Error(secret, { cause: secret }),
    { name: 'VideoError', get message() { assert.fail(); } }, new Proxy({}, { getPrototypeOf: assert.fail, get: assert.fail })]) {
    assert.equal(diagnostic(error), 'OpenAI video request failed.');
  }
});

test('preserves only stage, recognized provider codes and categories through JSON and SSE', async t => {
  const file = await clip(t);
  await rejected(mock([created, stored(), success, failure('UNSUPPORTED_FORMAT')]).client.upload(file),
    /^OpenAI get_metadata failed: MCP UNSUPPORTED_FORMAT\.$/);
  await rejected(mock([created, new Response(secret, { status: 403 })]).client.upload(file), /upload failed: PUT HTTP 403/);
  for (const [reply, pattern] of [
    [failure('INVALID_ARGUMENT'), /video_view failed: MCP INVALID_ARGUMENT: signals: empty/],
    [rpc({ content, structuredContent: { status: 'failed', error_message: 'Decode error ' + secret } }), /MCP media format or decoding error/],
    [failure('INVALID_TIME_RANGE'), /MCP INVALID_TIME_RANGE\.$/],
    [new Response(`data: ${JSON.stringify(failure(undefined, `Failed to decode ${secret}`))}\n\n`), /MCP media format or decoding error/],
    [rpc({ content, structuredContent: { error_code: 'SOURCE_EXPIRED' } }), /MCP SOURCE_EXPIRED/],
    [rpc({ content: [{ type: 'text', text: JSON.stringify({ error_code: 'INVALID_CURSOR', message: secret }) }] }), /MCP INVALID_CURSOR/],
    [{ jsonrpc: '2.0', id: 1, error: { code: -32602, message: `Invalid params: ${secret}` } }, /video_view failed: JSON-RPC -32602: signals: empty/],
    [new Response(secret, { status: 429 }), /video_view failed: POST HTTP 429/],
    [() => ({ ok: false, status: secret }), /invalid HTTP status/],
    [() => { throw new Error(secret, { cause: secret }); }, /video_view failed: network request failed/],
  ]) await rejected(mock([reply]).client.view(args), pattern);
});

test('opaque errors expose only fixed signal tags, never private prose, codes or fingerprints', async () => {
  const unknown = reply => rejected(mock([reply]).client.view(args),
    /^OpenAI video_view failed: (MCP|JSON-RPC): signals: empty; cause unknown; stop and ask the user\.$/, 'opaque');
  assert.equal(await unknown(failure('OPAQUE_CODE_AA123')), await unknown(failure('OPAQUE_CODE_AA124')));
  await unknown(failure('INVALID_ARGUMENTSXYZ\n' + secret));
  for (const code of [987654321, '-32602', -32001.5, secret]) {
    await unknown({ jsonrpc: '2.0', id: 1, error: { code, message: secret } });
  }
  for (const [message, signals] of [['', 'empty'], ['Invalid argument: ' + secret, 'empty'],
    ['TIMESTAMP packet Audio abc codec Codec format ' + secret, 'audio, packet, codec, format, timestamp']]) {
    const safe = await rejected(mock([failure('INVALID_ARGUMENT', message)]).client.view(args), /cause unknown/, 'opaque');
    assert.equal(safe, 'OpenAI video_view failed: MCP INVALID_ARGUMENT: signals: ' + signals + '; cause unknown; stop and ask the user.');
  }
});

test('specific media, range and outage errors are technical unless any restriction wins', async () => {
  for (const message of ['Invalid data found when processing input', 'corrupt input packet', 'corrupted packet',
    'invalid nal', 'missing picture', 'moov atom not found', 'unable to seek', 'seek failed', 'seeking error',
    'end must be', 'less than or equal to video duration', 'cursor is no longer valid', 'cursor invalid',
    'broken pipe', 'ffmpeg', 'ffprobe', 'avformat', 'avcodec', 'empty output', 'service unavailable', 'Failed to decode']) {
    for (const [extra, kind] of [['', 'technical'], [' HTTP 403', 'restricted'], [' no access', 'restricted']]) {
      const { client, requests } = mock([failure('INVALID_ARGUMENT', message + extra + ' ' + secret)]);
      await rejected(client.view(args), kind === 'technical' ? /INVALID_ARGUMENT: / : /do not retry/, kind);
      assert.equal(requests.length, 1);
    }
  }
  for (const status of [401, 403, 451]) {
    await rejected(mock([new Response('decode timeout', { status })]).client.view(args), /access denied/, 'restricted');
  }
});

test('snapshot allocation fails cleanly before creating a remote record', async t => {
  const file = await clip(t);
  const { client, requests } = mock([]);
  const alloc = Buffer.alloc;
  t.mock.method(Buffer, 'alloc', (size, ...args) => {
    if (size === mp4.length) throw new RangeError(secret);
    return alloc(size, ...args);
  });
  await rejected(client.upload(file), /memory.*snapshot.*Nothing uploaded/, 'technical');
  assert.equal(requests.length, 0);
});

test('PUT retries the same immutable bytes and URL, polling and metadata have separate budgets', async t => {
  const file = await clip(t);
  const timeout = t.mock.method(AbortSignal, 'timeout');
  const retry = t.mock.fn();
  const unavailable = () => new Response(secret, { status: 503 });
  const drop = async () => { await fs.writeFile(file, 'unapproved replacement'); throw new Error(secret); };
  const { client, requests } = mock([created, drop, unavailable(), stored(), unavailable(),
    () => { throw new Error(secret); }, success, unavailable(), failure('TIMEOUT'), metadata], undefined, retry);
  assert.equal(await client.upload(file), source_ref);
  assert.deepEqual(requests.map(r => r.method), ['POST', 'PUT', 'PUT', 'PUT', ...Array(6).fill('POST')]);
  for (const req of requests.slice(1, 4)) {
    assert.equal(req.url, put);
    assert.deepEqual(req.body, mp4);
    assert.equal(req.headers.get('authorization'), null);
  }
  assert.equal(new Set(requests.slice(4, 7).map(req => req.signal)).size, 1);
  assert.deepEqual(timeout.mock.calls.map(c => c.arguments[0]), [30_000, 120_000, 120_000, 120_000, 90_000, 60_000, 60_000, 60_000]);
  assert.equal(retry.mock.callCount(), 6);
  assert.equal(putTimeout(100 * 1024 * 1024 + 1), 202_000);
  assert.equal(putTimeout(512 * 1024 * 1024), 900_000);
});

test('finalization deadline interrupts polling, while a metadata deadline gets a fresh attempt', async t => {
  const file = await clip(t);
  const deadlines = new Map();
  t.mock.method(AbortSignal, 'timeout', ms => {
    const ctrl = new AbortController();
    deadlines.set(ms, ctrl);
    return ctrl.signal;
  });
  const expire = ms => ({ signal }) => {
    const ctrl = deadlines.get(ms);
    ctrl.abort(new Error(secret));
    signal.throwIfAborted();
  };
  const polling = mock([created, stored(), expire(90_000), success]);
  await rejected(polling.client.upload(file), /finalization failed: request timed out/, 'technical');
  assert.equal(polling.requests.length, 3);
  const before = t.mock.fn();
  const resumed = mock([created, stored(), success, expire(60_000), metadata], undefined, before);
  assert.equal(await resumed.client.upload(file), source_ref);
  assert.equal(before.mock.callCount(), 1);
  assert.notEqual(resumed.requests[3].signal, resumed.requests[4].signal);
});

test('metadata and PUT stop after two retries and recheck permission before every attempt', async t => {
  const file = await clip(t);
  for (const prefix of [[created], [created, stored(), success]]) {
    const before = t.mock.fn();
    const replies = Array.from({ length: 3 }, () => prefix.length === 1
      ? new Response(secret, { status: 502 }) : failure('UNAVAILABLE'));
    const { client, requests } = mock([...prefix, ...replies, metadata], undefined, before);
    await rejected(client.upload(file), /502|UNAVAILABLE/, 'technical');
    assert.equal(requests.length, prefix.length + 3);
    assert.equal(before.mock.callCount(), 2);
    const denied = mock([...prefix, new Response(secret, { status: 502 }), metadata], undefined,
      () => { throw new Error(secret); });
    await rejected(denied.client.upload(file), /unexpected request failure/, 'integrity');
    assert.equal(denied.requests.length, prefix.length + 1);
  }
});

test('upload stages never retry 4xx, restrictions, corrupt JSON or unrecognized failures', async t => {
  const file = await clip(t);
  for (const prefix of [[created], [created, stored()], [created, stored(), success]]) {
    for (const failure of [
      ...[400, 401, 403, 429, 451].map(status => Response.json({ error_code: 'TIMEOUT' }, { status })),
      new Response('No access: ffmpeg error', { status: 503 }),
      Response.json({ error_code: 'UNAVAILABLE', policy_denied: true }, { status: 502 }),
    ]) {
      const { client, requests } = mock([...prefix, failure, metadata], undefined, assert.fail);
      await rejected(client.upload(file), /do not retry|HTTP 400|HTTP 429/);
      assert.equal(requests.length, prefix.length + 1);
    }
  }
  for (const reply of [failure('UNAVAILABLE', '403'), failure('INVALID_ARGUMENT'), failure('DECODE_ERROR'),
    rpc({ isError: true, content: [], structuredContent: { error_code: 'TIMEOUT', http_status: 400 } }),
    new Response('{'), rpc({ ...failure('TIMEOUT').result, refusal: true })]) {
    const { client, requests } = mock([created, stored(), success, reply, metadata], undefined, assert.fail);
    await rejected(client.upload(file), /do not retry|cause unknown|DECODE_ERROR|Invalid JSON|TIMEOUT/);
    assert.equal(requests.length, 4);
  }
});

function interrupted(status, ...parts) {
  return new Response(new ReadableStream({
    pull(controller) {
      if (parts.length) controller.enqueue(Buffer.from(parts.shift()));
      else controller.error(new Error(secret));
    },
  }, { highWaterMark: 0 }), { status });
}

const denials = [
  { title: 'Forbidden' }, { meta: { policy_denied: true } }, { is_access_denied: true },
  { error_type: 'content_policy_violation' }, { extra: [{ context: { access_denied: true } }] },
  { extra: JSON.stringify({ nested: '[{"reason":"prohib\\u0069ted"}]' }) },
  { extra: '{"nested":[{"is_access_den\\u0069ed":true}]}' },
  ...['The caller does not have permission', 'You do not have the required permissions', 'Caller does not have access',
    'insufficient permissions', 'unauthenticated', 'prohibited']
    .map(title => ({ title })),
  { meta: { errors: [{ http_status: 401 }] } }, { error: { code: 403 } }, { details: [{ statusCode: 451 }] },
  { error: 403 }, { meta: { errors: [401] } }, { http_response: 451 },
];

test('denials anywhere outrank outages in MCP, JSON-RPC and later pages', async t => {
  const file = await clip(t);
  const first = rpc({ content: [{ type: 'text', text: '{"next_cursor":"next"}' }, ...content.slice(1)] });
  for (const denial of denials) {
    const structuredContent = { error_code: 'TIMEOUT', ...denial };
    for (const reply of [
      rpc({ content: [], isError: true, structuredContent }),
      rpc({ content: [], isError: true, structuredContent: { error_code: 'UNAVAILABLE' }, ...denial }),
      { jsonrpc: '2.0', id: 1, error: { code: -32000, data: { error_code: 'UNAVAILABLE', ...denial } } },
    ]) {
      const upload = mock([created, stored(), success, reply, metadata], undefined, assert.fail);
      await rejected(upload.client.upload(file), /do not retry/, 'restricted');
      assert.equal(upload.requests.length, 4);
      const { client, requests } = mock([first, reply, rpc({ content })]);
      await rejected(readWindow(params => client.view({ source_ref, ...params }), 'alias',
        { end: 2, modalities: ['frames', 'audio'] }, allowance()), /do not retry/, 'restricted');
      assert.equal(requests.length, 2);
    }
  }
});

test('PUT and metadata never retry a denial in 5xx, partial streams or bounded error prefixes', async t => {
  const file = await clip(t);
  const nested = text => '{"result":{"isError":true,"content":[{"type":"text","text":' + JSON.stringify(text).slice(0, -1);
  for (const prefix of [[created], [created, stored(), success]]) {
    for (const reply of [
      ...denials.map(value => Response.json(value, { status: 500 })),
      new Response('Access denied by content policy', { status: 500 }),
      new Response('Forbidden ' + 'x'.repeat(65536), { status: 503 }),
      interrupted(500, 'Access de', 'nied by content policy'),
      interrupted(200, 'Access de', 'nied by content policy'),
      interrupted(200, '{"meta":{"error_type":"content_policy_violation"'),
      interrupted(200, '{"error":"Upload failed\\', 'nforbidden'),
      interrupted(500, 'data: {"msg":"err\\n403"'),
      interrupted(500, '{"msg":"err\\n403'),
      interrupted(200, '{"msg":"err\\r\\t\\"\\/\\\\\\u0066orbidden'),
      interrupted(200, '{"data":"err\\nforbidden'),
      interrupted(500, 'HTTP 403 Forbidden'),
      interrupted(200, nested('{"message":"Upload failed\\nforbidden')),
      interrupted(200, nested('{"message":"Upload failed\\n403')),
      interrupted(200, nested('{"message":"Forbid\\u0064en')),
      interrupted(200, nested('{"message":"Forbid\\u0064en"}')),
      interrupted(200, 'data: ', nested('{"message":"Upload failed\\nforbidden')),
      interrupted(500, nested('{"message":"Upload failed\\n403')),
      interrupted(200, nested('[{"message":"Forbid\\u0064en')),
      interrupted(200, nested('{"policy_denied":true')),
      interrupted(200, nested('{"error":' + JSON.stringify('{"message":"Forbid\\u0064en').slice(0, -1))),
      interrupted(200, '{"meta":{"errors":[401]'),
      interrupted(200, '{"policy_denied":false,"is_access_denied":true'),
      interrupted(200, '{"text":"Frame at 403 forbidden"'),
      interrupted(200, '{"text":"Frame at 403 sec"'),
      interrupted(200, '{"text":"Audio [403.000s, forbidden'),
      ...['status', 'status_code', 'statusCode', 'http_status', 'httpStatus', 'http_status_code',
        'httpStatusCode', 'code', 'error_code', 'errorCode'].map(key => interrupted(500, '{"' + key + '":403')),
      interrupted(500, '{"text":"Frame at 403 seconds.","error":"access denied'),
      interrupted(500, 'data: {"meta":{"title":"Forbid\\u0064en"}}\n\n'),
    ]) {
      const retry = t.mock.fn();
      const { client, requests } = mock([...prefix, reply, stored(), success, metadata], undefined, retry);
      await rejected(client.upload(file), /do not retry/, 'restricted');
      assert.equal(retry.mock.callCount(), 0);
      assert.equal(requests.length, prefix.length + 1);
    }
  }
  const clean = mock([created, interrupted(500, 'temporary outage'), stored(), success,
    interrupted(200, 'connection dropped'), metadata]);
  assert.equal(await clean.client.upload(file), source_ref);
  assert.equal(clean.requests.length, 6);
});

test('an embedded client error stops HTTP 500 retries without inventing a denial', async t => {
  const file = await clip(t);
  for (const reply of [
    Response.json({ status: 400 }, { status: 500 }),
    Response.json({ nested: { http_status: 422 } }, { status: 500 }),
    interrupted(500, '{"status":400'), interrupted(500, '{"http_status":"422"'),
  ]) {
    const retry = t.mock.fn();
    const { client, requests } = mock([created, stored(), success, reply, metadata], undefined, retry);
    await rejected(client.upload(file), /HTTP 500|interrupted/, 'technical');
    assert.equal(retry.mock.callCount(), 0);
    assert.equal(requests.length, 4);
  }
});

test('oversized HTTP errors stop at the bound even without a recognizable denial', async t => {
  const file = await clip(t);
  let cancelled = false;
  const response = new Response(new ReadableStream({
    pull(controller) { controller.enqueue(Buffer.alloc(32768, 32)); },
    cancel() { cancelled = true; },
  }), { status: 500 });
  const { client, requests } = mock([created, response, stored()], undefined, assert.fail);
  await rejected(client.upload(file), /Oversized HTTP response; do not retry/, 'integrity');
  assert.equal(cancelled, true);
  assert.equal(requests.length, 2);
});

test('false flags, media data, timestamps and numeric dimensions are not denials', async () => {
  const extra = { meta: [{ is_access_denied: false, policy_denied: false, height: 403 }],
    mirror: JSON.stringify({ nested: { content_policy_violation: false } }) };
  const blocks = [{ type: 'text', text: 'Frame at 401 seconds.' }, { ...content[2], data: 'DENIED==' },
    { type: 'text', text: 'Audio [403.000s, 451.000s]' }, { ...content[4], data: 'REFUSAL=' }];
  const reply = rpc({ content: blocks, isError: true, structuredContent: { error_code: 'TIMEOUT', ...extra } });
  await rejected(mock([reply]).client.view(args), /TIMEOUT/, 'technical');
  await rejected(mock([Response.json(reply, { status: 500 })]).client.view(args), /HTTP 500/, 'technical');
  await rejected(mock([interrupted(200, 'data: ' + JSON.stringify(reply) + '\n\n')]).client.view(args),
    /interrupted/, 'technical');
});

test('interrupted continuations distinguish exact time labels and media from denial evidence', async () => {
  for (const [start, fragment] of [
    [398, '{"type":"text","text":"Frame at 403 seconds."'],
    [446, '{"type":"text","text":"Frame at 451 seconds.'],
    [398, '{"type":"text","text":"Frame at 40\\u0033 seconds."'],
    [398, '{"type":"text","text":"Audio [403.000s, 404.000s]"'],
    [398, '{"type":"text","text":"Frame at 403 sec'],
    [398, '{"type":"text","text":"Audio [403.000s, '],
    [398, '{"type":"text","text":"{\\"window_seconds\\":[398,403],\\"next_cur'],
    [398, '{"type":"text","text":"{\\"policy_denied\\":false,\\"height\\":403,'],
    [398, '{"status":200,"window_seconds":[398,403],"height":403,'],
    [398, '{"blocked":false,"refusal":false,"is_access_denied":false,"policy_denied":false'],
    [398, '{"type":"image","data":"DENIED=='],
    [398, '{"data":"REFUSAL=","type":"audio","mimeType":"audio/wav"}'],
  ]) {
    const end = start + 10;
    const page = [{ type: 'text', text: 'Frame at ' + start + ' seconds.' }, content[2]];
    const first = rpc({ content: [{ type: 'text', text: '{"next_cursor":"page2"}' }, ...page] });
    const { client, requests } = mock([first, interrupted(200, 'data: {"result":{"content":[', fragment)]);
    const result = await readWindow(params => client.view({ source_ref, ...params }), 'alias',
      { start, end, modalities: ['frames', 'audio'] }, allowance());
    const { coverage } = JSON.parse(result.details.blocks[0].text);
    assert.equal(coverage.error_kind, 'technical');
    assert.equal(coverage.failed_page, 2);
    assert.deepEqual(result.details.blocks.slice(1), page);
    assert.equal(requests.length, 2);
  }
});

test('deeply quoted interrupted JSON stops at the fragment depth bound', { timeout: 2000 }, async () => {
  let fragment = '{"message":"partial';
  for (let i = 0; i < 12; i++) fragment = '{"nested":' + JSON.stringify(fragment).slice(0, -1);
  const { client, requests } = mock([interrupted(200, fragment)]);
  await rejected(client.view(args), /interrupted/, 'technical');
  assert.equal(requests.length, 1);
});

test('resumes only uploaded file IDs, never a stored signed URL', async () => {
  const { client, requests } = mock([success, metadata]);
  for (const state of [null, {}, { stage: 'unknown', fileId: 'file_test' }, { stage: 'uploaded', fileId: '..' },
    { stage: 'finalized', fileId: 'file_test', download }, { stage: 'uploaded', fileId: 'file_test', download }]) {
    await rejected(client.resume(state), /checkpoint/, 'integrity');
  }
  assert.equal(requests.length, 0);
  assert.equal(await client.resume({ stage: 'uploaded', fileId: 'file_test' }), source_ref);
  assert.deepEqual(requests.map(r => r.url), [api + '/files/file_test/uploaded', api + '/ps/mcp']);
});

test('null diagnostics are absent, pending retrieval and retry are only valid on file endpoints', async t => {
  const file = await clip(t);
  const clean = { error_code: null, error: null, policy_denied: null };
  const pending = { ...clean, retrieval_index_status: 'pending' };
  const page = [{ type: 'text', text: JSON.stringify(clean) }];
  const { client } = mock([{ ...created, ...pending }, stored(), { status: 'retry', ...pending }, { ...success, ...pending },
    rpc({ content: [], structuredContent: { source_ref, ...clean } }), rpc({ content: page, structuredContent: clean, ...clean })]);
  assert.equal(await client.upload(file), source_ref);
  assert.deepEqual(await client.view(args), page);
  for (const extra of [pending, { status: 'retry' }]) {
    await rejected(mock([rpc({ content, structuredContent: extra })]).client.view(args), /Unresolved video/, 'integrity');
    await rejected(mock([created, stored(), success, rpc({ content: [], structuredContent: { source_ref, ...extra } })])
      .client.upload(file), /Unresolved video/, 'integrity');
  }
});

test('structured restrictions dominate explicit errors at every diagnostic layer', async () => {
  const invalid = { error_code: 'INVALID_ARGUMENT', message: 'Service unavailable ' + secret };
  for (const flags of [{ policy_denied: true }, { access_denied: true }, { blocked: true }, { refusal: secret }]) {
    for (const reply of [
      rpc({ isError: true, structuredContent: { ...invalid, ...flags }, content: [] }),
      rpc({ isError: true, structuredContent: { ...invalid, ...flags } }),
      rpc({ isError: true, structuredContent: invalid, error: flags, content: [] }),
      rpc({ isError: true, structuredContent: { ...invalid, data: flags }, content: [] }),
      rpc({ isError: true, structuredContent: invalid, content: [], ...flags }),
      rpc({ isError: true, structuredContent: invalid, content: [{ type: 'text', text: JSON.stringify(flags) }] }),
      rpc({ content: [{ type: 'text', text: JSON.stringify({ ...invalid, ...flags }) }] }),
      { jsonrpc: '2.0', id: 1, error: { code: -32602, message: secret, data: { ...invalid, ...flags } } },
      { ...rate(0.001), ...flags },
      rpc({ content, structuredContent: { data: flags } }),
    ]) {
      const { client, requests } = mock([reply, rpc({ content })]);
      const message = await rejected(client.view(args), /(?:restriction|access denied); do not retry/);
      assert.doesNotMatch(message, /invalid request|service failure|unrecognized/i);
      assert.equal(requests.length, 1);
    }
  }
});

test('timestamp labels are not HTTP errors; embedded refusals still stop a nominal success', async () => {
  const text = text => ({ type: 'text', text });
  const timed = [content[0], text('Frame at 401.000000000 seconds.'), content[2], text('403.000s'), content[2],
    text('Audio [403.000s, 406.000s]'), content[4]];
  assert.deepEqual(await mock([rpc({ content: timed })]).client.view(args), timed);
  for (const reply of [
    rpc({ content: timed, policy_denied: true }),
    rpc({ content: timed, structuredContent: { status: 403 } }),
    rpc({ content: timed, structuredContent: { status: 'permission_denied' } }),
    rpc({ content: [text('{"audio_status":"blocked","next_cursor":"more"}')] }),
    ...['HTTP 401', 'HTTP 403', 'Access denied', 'Blocked by policy'].map(message =>
      rpc({ content: [...timed, text(message + ' ' + secret)] })),
  ]) {
    const { client, requests } = mock([reply, rpc({ content })]);
    await rejected(client.view(args), /(?:restriction|access denied); do not retry/, 'restricted');
    assert.equal(requests.length, 1);
  }
});

test('auto-paging stops on a denial inside a later error or success, not on exact A/V time labels', async () => {
  const text = text => ({ type: 'text', text });
  const head = meta => text(JSON.stringify(meta));
  const first = rpc({ content: [head({ window_seconds: [401, 405], next_cursor: 'page2' }),
    text('401.000s'), content[2], text('Audio [401.000s, 403.000s]'), content[4]] });
  const second = [head({ next_cursor: 'page3' }), text('Frame at 403.000 seconds.'), content[2]];
  const last = rpc({ content: [head({}), text('Audio [403.000s, 405.000s]'), content[4]] });
  const read = client => readWindow(params => client.view({ source_ref, ...params }), 'alias',
    { start: 401, end: 405, fps: 0.5, modalities: ['frames', 'audio'] }, allowance());
  const valid = mock([first, rpc({ content: second }), last]);
  const result = await read(valid.client);
  assert.equal(valid.requests.length, 3);
  assert.equal(JSON.parse(result.details.blocks[0].text).coverage.partial, false);

  for (const reply of [
    rpc({ content: [text('Blocked by policy')], structuredContent: { status: 'failed' } }),
    rpc({ content: [text('Access denied')], structuredContent: { data: { error_code: 'INVALID_ARGUMENT' } } }),
    rpc({ content: [], isError: true, structuredContent: { error_code: 'INVALID_ARGUMENT', reason: 'content_policy_violation' } }),
    ...['finish_reason', 'type', 'reason', 'category', 'subcode'].map(key =>
      rpc({ content: second, structuredContent: { [key]: 'content_filter' } })),
  ]) {
    const { client, requests } = mock([first, reply, last]);
    await rejected(read(client), /(?:restriction|access denied); do not retry/);
    assert.equal(requests.length, 2);
  }
  for (const message of ["You don't have permission to view this video.",
    'You do not have sufficient permissions to view this video.', 'Unrecognized service instruction.']) {
    const { client, requests } = mock([first, rpc({ content: second, structuredContent: { message } }), last]);
    await rejected(read(client), /do not retry/);
    assert.equal(requests.length, 2);
  }
  const shadowed = [text('{"message":"Access denied","message":"Decode error"}')];
  for (const reply of [rpc({ isError: true, structuredContent: { error_code: 'DECODE_ERROR' }, content: shadowed }),
    rpc({ structuredContent: { status: 'failed' }, content: shadowed })]) {
    const { client, requests } = mock([first, reply, last]);
    await rejected(read(client), /Ambiguous video response; do not retry/);
    assert.equal(requests.length, 2);
  }
  const warning = 'This content may violate our usage policies.';
  await rejected(mock([failure('INVALID_ARGUMENT', warning)]).client.view(args), /restriction; do not retry/);
  const unclear = mock([first, rpc({ content: second, warnings: ['Unclassified notice'] }), last]);
  await rejected(read(unclear.client), /Unresolved video warning/, 'integrity');
  assert.equal(unclear.requests.length, 2);
  const errors = [{ code: 'INVALID_ARGUMENT' }];
  for (const reply of [rpc({ content: second, errors }), rpc({ content: second, structuredContent: { errors } }),
    rpc({ content: [head({ next_cursor: 'page3', errors })] })]) {
    const { client, requests } = mock([first, reply, last]);
    const result = await read(client);
    assert.equal(JSON.parse(result.details.blocks[0].text).coverage.error_kind, 'opaque');
    assert.equal(requests.length, 2);
  }
  const clean = { status: 'success', status_code: '200', http_status: 200, audio_status: 'present',
    notices: [], warning: null, blocked: false, duration_seconds: 451, height: 429 };
  const control = mock([first, rpc({ content: second, structuredContent: clean }), last]);
  await read(control.client);
  assert.equal(control.requests.length, 3);
  for (const status of [{ http_status: 451 }, { status_code: 429 }, { status: 'not_authorised' },
    { status: 'warning' }, { notice: 'Access denied' }, { notices: ['unknown'] }, { statusCode: 503 },
    { code: 'not_authorised' }, { code: 'PolicyViolation' }, { code: 'ContentRestricted' },
    { code: 'UNKNOWN' }, { restricted: true }, { accessDenied: true }, { status: 'rejected' }, { httpStatus: '429' }, { audio_status: 'warning' }, { status: 'retry' }]) {
    const replies = [rpc({ content: second, structuredContent: status }), rpc({ content: second, ...status }),
      rpc({ content: [head({ next_cursor: 'page3', ...status })] })];
    for (const reply of replies.flatMap(r => [r, new Response('data: ' + JSON.stringify(r) + '\n\n')])) {
      const { client, requests } = mock([first, reply, last]);
      await rejected(read(client), /do not retry/);
      assert.equal(requests.length, 2);
    }
  }
  const limited = rate(0.001).result.structuredContent;
  const messages = ['Request failed with HTTP 403.', '(HTTP 403)', 'HTTP/1.1 403', '{"status_code":403}',
    'code=401', '401', '403', 'Frame at 401 seconds. Extra text', '401.000s (HTTP 403)',
    'HTTP403', 'You do not have permission to view this recording.'];
  for (const denial of [
    ...messages.map(message => ({ content: [...second, text(message)] })),
    { content: [head({ next_cursor: 'page3', status_code: 403 })] },
    { content: [head({ next_cursor: 'page3', http_status: 403 })] },
    { content: [head({ next_cursor: 'page3', warning: 'Access denied' })] },
    { content: [head({ next_cursor: 'page3', audio_status: 'restricted' })] },
    { content: [head({ next_cursor: 'page3', warning: 'You do not have access to this video.' })] },
    { content: [head({ next_cursor: 'page3', warning: 'This content may violate our usage policies.' })] },
    { content: second, structuredContent: { code: 'AccessDenied' } },
    ...[{ http_status: 403, message: 'Access denied' }, ['HTTP 401']].flatMap(warning => [
      { content: [head({ next_cursor: 'page3', warning })] },
      { content: second, structuredContent: { warning } },
      { content: second, warning },
    ]),
    { content: second, status_code: '401' },
    { content: second, structuredContent: { status_code: 403 } },
    { content: second, structuredContent: { message: 'HTTP/1.1 403' } },
  ]) {
    for (const isError of [false, true]) {
      const reply = rpc({ ...denial, isError, structuredContent: {
        ...(isError ? limited : {}), message: secret, ...denial.structuredContent,
      } });
      const { client, requests } = mock([first, reply, last]);
      await rejected(read(client), /(?:restriction|access denied); do not retry/);
      assert.deepEqual(requests.map(r => r.body.params.arguments.cursor), [undefined, 'page2']);
    }
  }
  await rejected(mock([rpc({ isError: true, structuredContent: { error_code: 'INVALID_ARGUMENT' },
    content: first.result.content.slice(1) })]).client.view(args), /INVALID_ARGUMENT: signals: empty/);
  await rejected(mock([{ jsonrpc: '2.0', id: 1, error: { code: -32000, data: { status_code: 403 },
    message: secret } }]).client.view(args), /access denied; do not retry/);
});

test('technical and opaque page errors keep every validated page, not the failed cursor or media', async t => {
  const head = fields => ({ type: 'text', text: JSON.stringify(fields) });
  const cursor = 'opaque-private-continuation';
  const first = rpc({ content: [head({ window_seconds: [0, 2], next_cursor: cursor, audio_status: 'pending' }),
    content[1], content[2]] });
  const read = client => readWindow(params => client.view({ source_ref, ...params }), 'alias',
    { end: 2, fps: 1, modalities: ['frames', 'audio'] }, allowance());
  const outage = error_code => rpc({ isError: true, structuredContent: { error_code }, content: [] });
  const timer = new AbortController();
  const timeout = t.mock.method(AbortSignal, 'timeout', () => timer.signal);
  const aborted = ({ signal }) => {
    timer.abort(new Error(secret));
    signal.throwIfAborted();
  };
  const error = outage('UNAVAILABLE').result;
  const technical = [
    ...['TIMEOUT', 'UNAVAILABLE', 'DECODE_ERROR', 'INVALID_CURSOR', 'SOURCE_EXPIRED', 'INTERNAL_ERROR'].map(outage),
    ...['TIMEOUT', 'UNAVAILABLE', 'DECODE_ERROR'].map(error_code => failure(error_code, 'Unexpected service error ' + secret)),
    rpc({ ...error, isError: false }), rpc({ structuredContent: { data: { error_code: 'INVALID_CURSOR' } }, content }),
    new Response('event: message\ndata: ' + JSON.stringify(failure('UNAVAILABLE')) + '\n\n'),
    ...[{ message: secret }, { retry_after_seconds: 1 }, { other: false }].map(extra =>
      rpc({ ...error, structuredContent: { ...error.structuredContent, ...extra } })),
    ...[500, 502, 503, 504].map(status => new Response(secret, { status })),
    () => { throw new Error(secret); }, aborted,
  ];
  const opaque = [outage('INVALID_ARGUMENT'), failure('INVALID_ARGUMENT'), outage('OPAQUE_CODE_AA123'),
    rpc({ error_code: 'INVALID_ARGUMENT', content }), failure(undefined, 'Unexpected text ' + secret)];
  for (const reply of [...opaque, ...technical]) {
    const { client, requests } = mock([first, reply, rpc({ content })]);
    const result = await read(client);
    const { coverage, next_cursor } = JSON.parse(result.details.blocks[0].text);
    assert.deepEqual(result.details.blocks.slice(1), [content[1], content[2]]);
    assert.equal(next_cursor, null);
    assert.equal(coverage.partial, true);
    assert.equal(coverage.stop, 'page_error');
    assert.equal(coverage.pages, 1);
    assert.equal(coverage.failed_page, 2);
    assert.equal(coverage.error_kind, opaque.includes(reply) ? 'opaque' : 'technical');
    if (opaque.includes(reply)) assert.match(coverage.diagnostic, /cause unknown; stop and ask the user/);
    if (reply === aborted) assert.match(coverage.diagnostic, /request timed out/);
    if (reply?.result?.structuredContent?.error_code === 'SOURCE_EXPIRED') {
      assert.match(coverage.diagnostic, /a new upload requires fresh approval/);
      assert.doesNotMatch(result.content[0].text, /do not reupload/i);
    }
    assert.match(coverage.unread, /following pages.*unknown/i);
    assert.deepEqual(coverage.requested_window_seconds, [0, 2]);
    assert.equal(coverage.frames.status, 'partial');
    assert.equal(coverage.audio.status, 'pending');
    assert.doesNotMatch(JSON.stringify(result), /opaque-private|private|sediment|Unexpected|OPAQUE_CODE|sig=/);
    assert.deepEqual(requests.map(r => r.body.params.arguments.cursor), [undefined, cursor]);
  }
  assert.ok(timeout.mock.calls.every(c => c.arguments[0] === 120_000));
  timeout.mock.restore();
  for (const code of ['TIMEOUT', 'UNAVAILABLE', 'INVALID_ARGUMENT']) {
    await rejected(read(mock([outage(code)]).client), new RegExp('MCP ' + code));
  }
  const second = rpc({ content: [head({ next_cursor: 'c3' }), ...content.slice(3)] });
  const prefix = await read(mock([first, second, outage('INVALID_ARGUMENT')]).client);
  assert.deepEqual(prefix.details.blocks.slice(1), content.slice(1));
  assert.equal(JSON.parse(prefix.details.blocks[0].text).coverage.failed_page, 3);
  const partial = items => read(mock([rpc({ content: [head({ next_cursor: cursor }), ...items] }), outage('TIMEOUT')]).client);
  for (const [items, missing] of [[[], 'frames'], [content.slice(1, 3), 'audio'], [content.slice(3), 'frames']]) {
    const result = await partial(items);
    assert.equal(JSON.parse(result.details.blocks[0].text).coverage[missing].status, 'pending');
  }
  const restricted = [
    outage('PERMISSION_DENIED'), outage('CONTENT_POLICY_VIOLATION'), rpc({ ...error, access_denied: true }),
    ...[{ policy_denied: true }, { data: { blocked: true } }, { status: 403 }, { warnings: ['Access denied'] }].map(extra =>
      rpc({ ...error, structuredContent: { ...error.structuredContent, ...extra } })),
    { ...rpc(error), refusal: secret }, new Response('blocked by policy', { status: 503 }),
    rpc({ ...error, content: [{ type: 'text', text: 'Unavailable', blocked: true }] }),
  ];
  const integrity = [
    new Response('event: error\ndata: ' + JSON.stringify(rpc(error)) + '\n\n'), new Response('{"bad":'),
    new Response(JSON.stringify(rpc(error)).replace('"UNAVAILABLE"', '"FORBIDDEN","error_code":"UNAVAILABLE"')),
    rpc({ ...error, content: [{ type: 'image' }] }),
    { ...rpc(error), extra: false }, rpc({ ...error, content: 'bad' }), rpc({ ...error, isError: 'true' }), rpc({ ...error, content: [null] }),
    rpc({ content: [head({ next_cursor: cursor })] }), rpc({ content: [head({ frame_count: 1 })] }),
    rpc({ content: [head({ window_seconds: [1, 2] })] }), rpc({ content: [head({}), content[1], content[2]] }),
  ];
  for (const reply of [...restricted, ...integrity]) {
    const { client, requests } = mock([first, reply, rpc({ content })]);
    await rejected(read(client), /./, restricted.includes(reply) ? 'restricted' : 'integrity');
    assert.equal(requests.length, 2);
  }
  const ambiguous = rpc({ content: [...first.result.content, { type: 'text', text: 'private-unverified-text' }] });
  const untrusted = mock([ambiguous, outage('TIMEOUT')]);
  await rejected(read(untrusted.client), /do not retry/);
  assert.equal(untrusted.requests.length, 1);
  const bad = rpc({ content: [head({ next_cursor: cursor }), content[1], content[4]] });
  await rejected(read(mock([bad, outage('TIMEOUT')]).client), /Unpaired/);
});

test('streaming response limit cancels an oversized page before its body is fully read', async () => {
  let cancelled = false;
  const chunk = new Uint8Array(1024 * 1024);
  const body = new ReadableStream({
    pull(controller) { controller.enqueue(chunk); },
    cancel() { cancelled = true; },
  });
  await rejected(mock([new Response(body)]).client.view(args), /exceeds 16 MiB/);
  assert.equal(cancelled, true);
});

const unavailable = () => rpc({ isError: true, structuredContent: { error_code: 'UNAVAILABLE' }, content: [] });
const busy = () => new Response('Service unavailable', { status: 503 });

test('view retries transient outages on the same request after backoff and verification', async t => {
  const events = [];
  t.mock.method(require('node:timers/promises'), 'setTimeout', async ms => events.push(ms));
  const timeout = t.mock.method(AbortSignal, 'timeout');
  for (const reply of [busy(), () => { throw new Error(secret); }, interrupted(200), unavailable()]) {
    const { client, requests } = mock([reply, rpc({ content })], undefined, () => events.push(requests.length));
    assert.deepEqual(await client.view(args), content);
    assert.deepEqual(events.splice(0), [2000, 1]);
    assert.equal(requests.length, 2);
    assert.deepEqual(requests[1].body, requests[0].body);
  }
  const { client, requests } = mock([busy(), busy(), busy(), rpc({ content })], undefined,
    () => events.push(requests.length));
  await rejected(client.view(args), /HTTP 503/, 'technical');
  assert.deepEqual(events, [2000, 1, 4000, 2]);
  assert.equal(requests.length, 3);
  assert.equal(new Set(requests.map(request => request.signal)).size, 1);
  assert.deepEqual(timeout.mock.calls.map(c => c.arguments[0]), Array(5).fill(60_000));
});

test('view never retries a refusal, client failure, ambiguous response or decoding error', async t => {
  const wait = t.mock.method(require('node:timers/promises'), 'setTimeout', async () => {});
  for (const [reply, kind] of [
    [new Response('Service unavailable', { status: 403 }), 'restricted'],
    [new Response('Blocked by policy', { status: 500 }), 'restricted'],
    [Response.json({ error_code: 'UNAVAILABLE', nested: { refusal: true } }, { status: 503 }), 'restricted'],
    [Response.json({ error_code: 'UNAVAILABLE' }, { status: 422 }), 'technical'],
    [new Response('Service unavailable', { status: 429 }), 'technical'],
    [failure('UNKNOWN'), 'opaque'], [new Response('{"bad":'), 'integrity'],
    [new Response('{"bad":', { status: 503 }), 'integrity'],
    [failure('DECODE_ERROR'), 'technical'], [failure('UNAVAILABLE', 'Failed to decode video'), 'technical'],
    [Response.json({ error_code: 'DECODE_ERROR' }, { status: 503 }), 'technical'],
    [new Response('Failed to decode video', { status: 503 }), 'technical'],
    [Response.json({ error_code: 'UNKNOWN' }, { status: 503 }), 'technical'],
    [interrupted(200, '{"error":"decode failure'), 'technical'],
  ]) {
    const { client, requests } = mock([reply, rpc({ content })], undefined, assert.fail);
    await rejected(client.view(args), /./, kind);
    assert.equal(requests.length, 1);
  }
  assert.equal(wait.mock.callCount(), 0);
});

test('view retries stop on failed verification, cancellation or exhausted time budget', async t => {
  const ctrl = new AbortController();
  const wait = t.mock.method(require('node:timers/promises'), 'setTimeout', async () => {});
  const unverified = mock([busy(), rpc({ content })]);
  await rejected(unverified.client.view(args), /HTTP 503/, 'technical');
  assert.equal(unverified.requests.length, 1);
  const denied = mock([busy(), rpc({ content })], undefined, () => { throw new Error(secret); });
  await rejected(denied.client.view(args), /unexpected request failure/, 'integrity');
  assert.equal(denied.requests.length, 1);
  const cancelled = mock([busy(), rpc({ content })], ctrl.signal, () => ctrl.abort(new Error(secret)));
  await assert.rejects(cancelled.client.view(args), e => e.name === 'AbortError' && privateError(e));
  assert.equal(cancelled.requests.length, 1);
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  const slow = mock([() => { now = 59_000; return busy(); }, rpc({ content })], undefined, assert.fail);
  await rejected(slow.client.view(args), /HTTP 503/, 'technical');
  assert.equal(slow.requests.length, 1);
  assert.equal(wait.mock.callCount(), 2);
  const late = mock([busy(), rpc({ content })], undefined, () => { now += 60_000; });
  await rejected(late.client.view(args), /timed out/, 'technical');
  assert.equal(late.requests.length, 1);
});

test('view stops on a denial after an outage and cannot reset its budget through a throttle', async t => {
  t.mock.method(require('node:timers/promises'), 'setTimeout', async () => {});
  const verify = t.mock.fn();
  const denied = mock([busy(), failure('CONTENT_POLICY_VIOLATION'), rpc({ content })], undefined, verify);
  await rejected(denied.client.view(args), /do not retry/, 'restricted');
  assert.equal(denied.requests.length, 2);
  assert.equal(verify.mock.callCount(), 1);
  const mixed = mock([unavailable(), rate(0.001), rate(0.001), rpc({ content })], undefined, verify);
  await rejected(mixed.client.view(args), /retries 2\/2/);
  assert.equal(mixed.requests.length, 3);
  assert.equal(verify.mock.callCount(), 3);
});

test('rechecks authorization before a permitted rate retry', async t => {
  const fetch = t.mock.fn(async () => Response.json(rate(0.001)));
  const client = createClient({ token, fetch, beforeRetry: async () => { throw new Error(secret); } });
  await rejected(client.view(args), /unexpected request failure/);
  assert.equal(fetch.mock.callCount(), 1);
});

test('policy, denial, ambiguous and text-only throttles never retry', async () => {
  const limited = rate(0.001).result;
  for (const [reply, pattern] of [
    [failure('PERMISSION_DENIED'), /access denied; do not retry/],
    [failure('CONTENT_POLICY_VIOLATION'), /policy or safety restriction; do not retry/],
    [failure(undefined, `Too many requests. ${secret}`), /rate limit/],
    [rpc({ ...limited, isError: false }), /RATE_LIMITED.*do not retry/],
    [{ ...rpc(limited), extra: true }, /Ambiguous.*do not retry/],
    [new Response('event: error\ndata: ' + JSON.stringify(rpc(limited)) + '\n\n'), /do not retry/],
    [new Response(JSON.stringify(rpc(limited)).replace('"RATE_LIMITED"', '"FORBIDDEN","error_code":"RATE_LIMITED"')), /do not retry/],
    [rpc({ ...limited, content: [{ type: 'text', text: `Rate limited; blocked by policy ${secret}` }] }), /do not retry/],
    [rpc({ ...limited, structuredContent: { ...limited.structuredContent, error: { message: 'Access denied' } } }), /do not retry/],
    [rpc({ ...limited, content: [content[2]] }), /RATE_LIMITED/],
    [rpc({ ...limited, policy_denied: true }), /do not retry/],
    [rpc({ ...limited, structuredContent: { ...limited.structuredContent, error_message: 'Forbidden' } }), /do not retry/],
    [new Response(secret, { status: 403 }), /HTTP 403.*do not retry/],
  ]) {
    const { client, requests } = mock([reply, rpc({ content })]);
    await rejected(client.view(args), pattern);
    assert.equal(requests.length, 1);
  }
});

test('retries only a bounded number of server-specified short waits', async () => {
  const { client, requests } = mock([rate(0.001), rpc({ content })]);
  assert.deepEqual(await client.view(args), content);
  assert.deepEqual(requests[0].body, requests[1].body);
  const withText = rpc({ ...rate(0.001).result, content: [{ type: 'text', text: 'Rate limited.' }] });
  const overBudget = mock([withText, rate(60)]);
  await rejected(overBudget.client.view(args), /retries 1\/5, maximum 60s total wait/);
  assert.equal(overBudget.requests.length, 2);
  for (const seconds of [0, 61, -1, '1', { toString: secret }, 0.001]) {
    const limited = mock(Array(7).fill(rate(seconds)));
    await rejected(limited.client.view(args), /RATE_LIMITED: rate limit exceeded .*retries [05]\/5, maximum 60s total wait/);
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
