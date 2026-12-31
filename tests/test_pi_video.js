'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { realpathSync } = require('node:fs');
const register = require('../tools/pi/video');
// Never use the developer's upload cache, settings or consent in these tests.
test.beforeEach(t => {
  const fs = require('node:fs');
  const { join } = require('node:path');
  const dir = realpathSync(fs.mkdtempSync(join(require('node:os').tmpdir(), 'pi-video-profile-')));
  const env = { LOCALAPPDATA: dir, PI_CODING_AGENT_DIR: dir, PI_VIDEO_AUTO_APPROVE: '' };
  const previous = { ...process.env };
  Object.assign(process.env, env);
  t.after(() => {
    for (const key of Object.keys(env)) {
      if (previous[key] === undefined) delete process.env[key];
      else process.env[key] = previous[key];
    }
    fs.rmSync(dir, { recursive: true, force: true });
  });
});
const model = { provider: 'openai-codex', api: 'openai-codex-responses', id: 'gpt-6.3-astra',
  baseUrl: 'https://chatgpt.com/backend-api', input: ['text', 'image'] };

function token(account, user = 'A', sub = 'A') {
  const claims = { sub, 'https://api.openai.com/auth': { chatgpt_account_id: account, chatgpt_user_id: user } };
  return 'test.' + Buffer.from(JSON.stringify(claims)).toString('base64url') + '.test';
}

function setup(sessionManager) {
  const events = {};
  const pi = {
    on: (name, callback) => { events[name] = callback; },
    registerFlag: (name, flag) => { pi.flag = { name, ...flag }; },
    registerTool: tool => { pi.tool = tool; },
    getSettings: () => ({ images: { blockImages: pi.block }, video: pi.video }),
    getFlag: name => name === pi.flag.name && pi.allowed,
  };
  register(pi);
  const ctx = { sessionManager, cwd: process.cwd(), model: { ...model }, hasUI: false,
    modelRegistry: { isUsingOAuth: () => true, getApiKeyAndHeaders: async () => ({ ok: true, apiKey: token('first') }) } };
  const run = (args, signal, id = 'call_1|fc_a') => pi.tool.execute(id, args, signal, undefined, ctx);
  return { pi, ctx, events, run };
}

test('only registers a deferred declaration; blocks nested calls that lose native media', async () => {
  const { pi, events } = setup();
  assert.equal(pi.tool.name, 'video_view');
  assert.equal(pi.tool.exposure, 'deferred');
  assert.equal(pi.tool.promptSnippet, undefined);
  assert.equal(pi.tool.namespace, undefined);
  assert.equal(pi.tool.annotations.openWorldHint, true);
  assert.equal(events.tool_call({ toolName: 'other', parentToolCallId: 'c' }), undefined);
  assert.equal(events.tool_call({ toolName: 'video_view' }), undefined);
  assert.equal(events.tool_call({ toolName: 'video_view', parentToolCallId: 'c' }).block, true);
  assert.equal(await events.before_provider_request({}, {}), undefined);
});

test('message_end marks only exact assistant Audio/Video outages for Pi turn retry', () => {
  const { message_end } = setup().events;
  const audio = 'Audio processing is temporarily unavailable. Please try again.';
  const base = { role: 'assistant', stopReason: 'error', content: [], errorMessage: audio };
  for (const prefix of ['', 'Codex error: ']) {
    for (const outage of [audio, audio.replace('Audio', 'Video')]) {
      const message = Object.freeze({ ...base, errorMessage: prefix + outage });
      const result = message_end({ message });
      assert.deepEqual(result, { message: { ...message, errorMessage: 'Service unavailable: ' + message.errorMessage } });
      assert.equal(message_end(result), undefined);
    }
  }
  for (const change of [{ role: 'toolResult' }, { stopReason: 'aborted' }, { stopReason: 'stop' },
    ...[undefined, [audio], 'Blocked by policy', 'Codex error: Access denied', 'Decode error',
      'HTTP 403: ' + audio, audio + ' Refused.', audio + '\n', audio.toLowerCase(), audio.slice(0, -1),
      audio.replace('Audio', 'Image')].map(errorMessage => ({ errorMessage }))]) {
    assert.equal(message_end({ message: Object.freeze({ ...base, ...change }) }), undefined);
  }
});

test('fail closed before upload for unsupported provider, endpoint, account, settings or input', async () => {
  for (const change of [{ provider: 'other' }, { api: 'openai-responses' }, { id: 'other' },
    { baseUrl: 'https://chatgpt.com.example.org/backend-api' }, { input: ['text'] }]) {
    const { ctx, run } = setup();
    Object.assign(ctx.model, change);
    await assert.rejects(run({ path: 'private.mp4' }), /requires/);
  }
  const { pi, ctx, run } = setup();
  pi.block = true;
  await assert.rejects(run({ path: 'private.mp4' }), /requires/);
  pi.block = false;
  for (const args of [{}, { source_ref: 'unknown' }, { path: 'test.mp4', source_ref: 'a' },
    { path: 'test.mp4', cursor: 'b' }, { path: 'test.mp4', start: 2, end: 1 },
    { path: 'test.mp4' }, { path: '//server/private.mp4' }]) await assert.rejects(run(args));
  ctx.modelRegistry.isUsingOAuth = () => false;
  await assert.rejects(run({ path: 'private.mp4' }), /requires/);
});

function uploadFixture(t) {
  const fs = require('node:fs');
  const { join } = require('node:path');
  const dir = process.env.LOCALAPPDATA;
  const path = join(dir, 'personal-title.mp4');
  const settings = join(dir, 'settings.json');
  const cache = join(dir, 'agent-sync', 'pi-video-uploads.json');
  const bytes = Buffer.from('000000186674797069736f6d0000020069736f6d6d703432', 'hex');
  fs.writeFileSync(path, bytes);
  const url = 'https://files.oaiusercontent.com/file-id?sig=private';
  const calls = [], replies = [], seen = [], puts = [];
  const rpc = result => ({ jsonrpc: '2.0', id: 1, result });
  const failure = (error_code, extra) => rpc({ isError: true, content: [], structuredContent: { error_code, ...extra } });
  let id = 0;
  t.mock.method(globalThis, 'fetch', async (endpoint, init) => {
    if (init.method === 'PUT') {
      calls.push('PUT');
      puts.push(Buffer.from(await new Response(init.body).arrayBuffer()));
      return new Response(null, { status: 201 });
    }
    const { params } = JSON.parse(init.body);
    const op = params ? params.name.split('.').at(-1) : endpoint.split('/').at(-1);
    calls.push(op);
    if (op === 'files') return Response.json({ file_id: 'id' + ++id, upload_url: url });
    if (op === 'uploaded') return Response.json({ status: 'success', download_url: url });
    if (op === 'get_metadata') return Response.json(rpc({ content: [], structuredContent: { source_ref: 'sediment://private-' + id } }));
    seen.push(params.arguments.source_ref);
    let reply = replies.shift();
    if (typeof reply === 'function') reply = reply();
    return reply instanceof Response ? reply : Response.json(reply ?? rpc({ content: [head({ duration_seconds: 1 })] }));
  });
  const session = (method = 'flag', manager) => {
    const { ctx, pi, run } = setup(manager);
    if (method === 'flag') pi.allowed = path;
    if (method === 'auto') {
      pi.video = { autoApproveUploads: true };
      fs.writeFileSync(settings, JSON.stringify({ video: pi.video }));
    }
    const confirm = t.mock.fn(async () => true);
    ctx.hasUI = true;
    ctx.ui = { confirm };
    return { ctx, pi, run, confirm };
  };
  return { session, fs, join, dir, path, cache, settings, bytes, calls, replies, seen, puts, failure, rpc };
}

const freshCalls = ['files', 'PUT', 'uploaded', 'get_metadata', 'video_view'];

test('only explicit user consent skips the upload prompt, not a project setting, strings or malformed settings', async t => {
  const { session, fs, path, settings, calls } = uploadFixture(t);
  const { pi, confirm, run } = session('interactive');
  confirm.mock.mockImplementation(async () => false);
  for (const [global, effective] of [[undefined, undefined], [false, true], ['true', true], [true, 'true'], [true, false], ['bad', true]]) {
    pi.video = { autoApproveUploads: effective };
    fs.writeFileSync(settings, global === 'bad' ? '{' : JSON.stringify({ video: { autoApproveUploads: global } }));
    await assert.rejects(run({ path }), /declined/);
  }
  pi.video = undefined;
  process.env.PI_VIDEO_AUTO_APPROVE = 'true';
  await assert.rejects(run({ path }), /declined/);
  assert.equal(confirm.mock.callCount(), 7);
  assert.equal(calls.length, 0);
  process.env.PI_VIDEO_AUTO_APPROVE = '1';
  pi.video = { autoApproveUploads: false };
  await assert.rejects(run({ path }), /declined/);
  pi.video = undefined;
  await assert.rejects(run({ path }), /declined/); // malformed '{' in user settings must fail closed
  fs.writeFileSync(settings, '{}');
  await run({ path });
  assert.deepEqual(calls, freshCalls);
  assert.equal(confirm.mock.callCount(), 9);
});

test('a project replacing video cannot erase a user opt-out and enable environment consent', async t => {
  const { session, fs, join, dir, path, settings, calls } = uploadFixture(t);
  await session().run({ path }); // Prime the upload cache where supported.
  assert.deepEqual(calls.splice(0), freshCalls);
  fs.writeFileSync(settings, JSON.stringify({ video: { autoApproveUploads: false } }));
  process.env.PI_VIDEO_AUTO_APPROVE = '1';
  const project = join(dir, '.pi');
  fs.mkdirSync(project);
  // Exercise Pi's actual merge when installed; bare Node runs replay its scalar replacements.
  const manager = join(require('node:path').dirname(process.execPath),
    'node_modules/@earendil-works/pi-coding-agent/dist/core/settings-manager.js');
  const SettingsManager = fs.existsSync(manager) && require(manager).SettingsManager;
  for (const video of [null, 1]) {
    fs.writeFileSync(join(project, 'settings.json'), JSON.stringify({ video }));
    const { pi, confirm, run } = session('interactive');
    pi.video = SettingsManager ? SettingsManager.create(dir, dir).getSettings().video : video;
    assert.equal(pi.video, video);
    confirm.mock.mockImplementation(async () => false);
    await assert.rejects(run({ path }), /declined/);
    assert.equal(confirm.mock.callCount(), 1);
    assert.deepEqual(calls, []);
  }
});

test('auto-approval still validates canonical path, size, type, OAuth and principal before network access', async t => {
  const { session, fs, join, dir, path, calls, bytes } = uploadFixture(t);
  const { ctx, run, confirm } = session('auto');
  const link = join(dir, 'link');
  const target = join(dir, 'target');
  fs.mkdirSync(target);
  fs.symlinkSync(target, link, 'junction');
  fs.writeFileSync(join(target, 'clip.mp4'), bytes);
  await assert.rejects(run({ path: join(link, 'clip.mp4') }), /canonical path/);
  await assert.rejects(run({ path: path + '.mov' }), /MP4 or WebM/);
  await assert.rejects(run({ path: '//server/share/file.mp4' }), /local/);
  fs.writeFileSync(path, 'bad');
  await assert.rejects(run({ path }), /contents/);
  fs.truncateSync(path, 512 * 1024 * 1024 + 1);
  await assert.rejects(run({ path }), /512 MiB/);
  fs.writeFileSync(path, bytes);
  ctx.modelRegistry.isUsingOAuth = () => false;
  await assert.rejects(run({ path }), /requires/);
  ctx.modelRegistry.isUsingOAuth = () => true;
  let n = 0;
  ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('first', String(n++)) });
  await assert.rejects(run({ path }), /account changed/);
  assert.equal(calls.length, 0);
  assert.equal(confirm.mock.callCount(), 0);
});

if (process.platform === 'win32') {
  test('DPAPI hit reuses the entire upload, seals a new alias, and requires consent before lookup', async t => {
    const { session, fs, join, dir, path, cache, calls, seen, puts, bytes } = uploadFixture(t);
    const first = session('auto');
    const initial = receipt(await first.run({ path }));
    assert.equal(initial.upload_reused, undefined);
    assert.equal(first.confirm.mock.callCount(), 0);
    assert.deepEqual(calls.splice(0), freshCalls);
    assert.deepEqual(puts, [bytes]);
    const before = fs.readFileSync(cache, 'utf8');
    assert.doesNotMatch(before, /personal-title|\.mp4|sediment|private-|first|file-id/);
    assert.deepEqual(fs.readdirSync(join(dir, 'agent-sync')), ['pi-video-uploads.json']);
    const fsp = require('node:fs/promises');
    const open = t.mock.method(fsp, 'open');
    const interactive = session('interactive');
    interactive.confirm.mock.mockImplementationOnce(async () => false);
    await assert.rejects(interactive.run({ path }), /declined/);
    assert.equal(open.mock.callCount(), 0);
    assert.equal(calls.length, 0);
    const renamed = join(dir, 'new-name.mp4');
    fs.copyFileSync(path, renamed);
    const meta = receipt(await interactive.run({ path: renamed }));
    assert.equal(meta.upload_reused, true);
    assert.equal(interactive.confirm.mock.callCount(), 2);
    assert.match(interactive.confirm.mock.calls[1].arguments[1], /Reuse.*entire file/);
    const branch = [];
    const manager = { getBranch: () => branch, getSessionFile: () => 'second.jsonl', getSessionId: () => 'second' };
    const second = session('flag', manager);
    second.pi.appendEntry = (customType, data) => branch.push({ type: 'custom', customType, data });
    const reused = receipt(await second.run({ path }));
    assert.equal(reused.upload_reused, true);
    assert.notEqual(reused.source_ref, initial.source_ref);
    assert.equal(branch.length, 1);
    assert.doesNotMatch(JSON.stringify([branch, reused]), /sediment|private-|personal-title/);
    await session('flag', manager).run({ source_ref: reused.source_ref });
    assert.equal(receipt(await session('auto').run({ path })).upload_reused, true);
    assert.deepEqual(calls, Array(4).fill('video_view'));
    assert.deepEqual(seen, Array(5).fill('sediment://private-1'));
    assert.equal(puts.length, 1);
  });

  test('a junctioned cache folder permits neither reuse nor writes through the junction', async t => {
    const { session, fs, join, dir, path, cache, calls } = uploadFixture(t);
    await session().run({ path });
    assert.deepEqual(calls.splice(0), freshCalls);
    const before = fs.readFileSync(cache);
    const folder = join(dir, 'agent-sync');
    const target = join(dir, 'redirected');
    fs.renameSync(folder, target);
    fs.symlinkSync(target, folder, 'junction');
    await session().run({ path });
    assert.deepEqual(calls, freshCalls);
    assert.deepEqual(fs.readdirSync(target), ['pi-video-uploads.json']);
    assert.deepEqual(fs.readFileSync(join(target, 'pi-video-uploads.json')), before);
  });

  test('changed bytes, changed principal, relabelled DPAPI blobs and damaged cache all miss safely', async t => {
    const { session, fs, path, cache, calls, bytes, puts } = uploadFixture(t);
    const fresh = async (user = 'A') => {
      const { run, ctx } = session();
      ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('first', user) });
      assert.equal(receipt(await run({ path })).upload_reused, undefined);
      assert.deepEqual(calls.splice(0), freshCalls);
      return JSON.parse(fs.readFileSync(cache, 'utf8'));
    };
    const original = await fresh();
    const [key] = Object.keys(original);
    const other = await fresh('B');
    const changed = Buffer.from(bytes);
    changed[changed.length - 1] ^= 1;
    fs.writeFileSync(path, changed);
    const modified = await fresh();
    assert.equal(Object.keys(modified).length, 3);
    assert.deepEqual(puts.at(-1), changed);
    fs.writeFileSync(path, bytes);
    for (const index of [other, modified]) {
      const blob = Object.values(index).at(-1);
      fs.writeFileSync(cache, JSON.stringify({ [key]: blob }));
      await fresh();
    }
    fs.writeFileSync(cache, '{not json');
    await fresh();
    fs.writeFileSync(cache, JSON.stringify({ [key]: 'QUJD' }));
    await fresh();
  });

  for (const code of ['SOURCE_EXPIRED', 'SOURCE_NOT_FOUND']) {
    test(code + ' replaces only a stale cache hit with a single fresh upload and the same approved snapshot', async t => {
      const { session, fs, path, cache, bytes, calls, replies, failure, puts, seen } = uploadFixture(t);
      await session().run({ path });
      calls.length = 0;
      const stale = fs.readFileSync(cache, 'utf8');
      replies.push(failure(code));
      const open = t.mock.method(require('node:fs/promises'), 'open');
      const { run, confirm } = session('interactive');
      const meta = receipt(await run({ path }));
      assert.equal(confirm.mock.callCount(), 1);
      assert.equal(meta.upload_reused, undefined);
      assert.deepEqual(calls.splice(0), ['video_view', ...freshCalls]);
      assert.deepEqual(puts, [bytes, bytes]);
      assert.equal(open.mock.calls.filter(c => c.arguments[0] === path).length, 1);
      assert.notEqual(fs.readFileSync(cache, 'utf8'), stale);
      await run({ source_ref: meta.source_ref });
      assert.equal(receipt(await session().run({ path })).upload_reused, true);
      assert.deepEqual(calls, ['video_view', 'video_view']);
      assert.deepEqual(seen, [1, 1, 2, 2, 2].map(id => 'sediment://private-' + id));
    });
  }

  test('stale cache recovery stops if the approved file changes during the window', async t => {
    const { session, fs, path, cache, calls, replies, failure } = uploadFixture(t);
    await session().run({ path });
    calls.length = 0;
    replies.push(() => {
      fs.appendFileSync(path, 'changed');
      return failure('SOURCE_EXPIRED');
    });
    await assert.rejects(session().run({ path }), /changed before upload/);
    assert.deepEqual(calls, ['video_view']);
    assert.deepEqual(JSON.parse(fs.readFileSync(cache, 'utf8')), {});
  });

  test('a later cached page expiring restarts the original window without leaking partial media', async t => {
    const { session, path, calls, replies, failure, rpc } = uploadFixture(t);
    await session().run({ path });
    calls.length = 0;
    replies.push(rpc({ content: [head({ next_cursor: 'p2', duration_seconds: 2 })] }),
      failure('SOURCE_NOT_FOUND', { message: 'Video source not found.' }));
    const result = receipt(await session().run({ path, end: 1 }));
    assert.equal(result.duration_seconds, 1);
    assert.equal(result.upload_reused, undefined);
    assert.deepEqual(calls, ['video_view', 'video_view', ...freshCalls]);
  });

  test('a repeated expiry cannot trigger another upload, and expiry after an identity change cannot upload at all', async t => {
    const { session, path, calls, replies, failure } = uploadFixture(t);
    await session().run({ path });
    calls.length = 0;
    const expired = failure('SOURCE_EXPIRED');
    replies.push(expired, expired);
    await assert.rejects(session().run({ path }), /SOURCE_EXPIRED/);
    assert.deepEqual(calls.splice(0), ['video_view', ...freshCalls]);
    const { run, ctx } = session();
    replies.push(() => {
      ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('changed') });
      return expired;
    });
    await assert.rejects(run({ path }), /access changed/);
    assert.deepEqual(calls, ['video_view']);
  });

  test('denial, mixed errors, opaque failures and malformed or non-expiry responses never evict or upload', async t => {
    const { session, fs, path, cache, calls, replies, failure } = uploadFixture(t);
    await session().run({ path });
    calls.length = 0;
    const sealed = fs.readFileSync(cache, 'utf8');
    for (const [reply, pattern] of [
      [new Response('SOURCE_EXPIRED', { status: 403 }), /restricted/],
      [failure('SOURCE_EXPIRED', { policy_denied: true }), /restricted/],
      [failure('SOURCE_EXPIRED', { warning: 'other' }), /integrity/],
      [failure('SOURCE_EXPIRED', { message: 'rate limited' }), /technical.*Do not reupload/],
      [failure('INVALID_ARGUMENT', { message: 'SOURCE_EXPIRED' }), /opaque/],
      [failure('INVALID_CURSOR'), /technical/],
      [new Response('{"error_code":"SOURCE_EXPIRED"'), /integrity/],
    ]) {
      replies.push(reply);
      await assert.rejects(session().run({ path }), pattern);
      assert.deepEqual(calls.splice(0), ['video_view']);
      assert.equal(fs.readFileSync(cache, 'utf8'), sealed);
    }
  });

  test('only the most recent 64 uploads are retained, and a failed seal never becomes plaintext', async t => {
    const { fs, cache, dir, join } = uploadFixture(t);
    const references = require('../tools/pi/video/references.js');
    const refs = references({}, async () => 'QUJD');
    const state = { stage: 'ready', ref: 'sediment://private' };
    await refs.uploadCache('p', '0').remember(state);
    const before = Object.keys(JSON.parse(fs.readFileSync(cache, 'utf8')))[0];
    for (let i = 1; i <= 64; i++) await refs.uploadCache('p', String(i)).remember(state);
    const entries = JSON.parse(fs.readFileSync(cache, 'utf8'));
    assert.equal(Object.keys(entries).length, 64);
    assert.equal(entries[before], undefined);
    const failed = references({}, async () => { throw new Error('DPAPI unavailable'); });
    await failed.uploadCache('p', '65').remember(state);
    assert.deepEqual(JSON.parse(fs.readFileSync(cache, 'utf8')), entries);
    assert.deepEqual(fs.readdirSync(join(dir, 'agent-sync')), ['pi-video-uploads.json']);
  });
}

test('an upload requires exact approval; only active matching calls receive media', async t => {
  const { mkdtempSync, writeFileSync, unlinkSync, rmdirSync } = require('node:fs');
  const { join } = require('node:path');
  const dir = realpathSync(mkdtempSync(join(require('node:os').tmpdir(), 'pi-test-')));
  const path = join(dir, 'sample.mp4');
  writeFileSync(path, 'not uploaded');
  t.after(() => { unlinkSync(path); rmdirSync(dir); });
  const { pi, ctx, events, run } = setup();
  const hosted = require('../tools/pi/video/hosted.js');
  const upload = t.mock.fn(async () => 'ref');
  const view = t.mock.fn(async ({ cursor }) => [{ type: 'text', text: cursor ? '{}' : '{"next_cursor":"p2"}' },
    { type: 'audio', mimeType: 'audio/wav', data: 'YWJj' }]);
  t.mock.method(hosted, 'createClient', () => ({ upload, view }));
  pi.allowed = path + '.mp4';
  await assert.rejects(run({ path }), /confirmation/);
  ctx.hasUI = true;
  ctx.ui = { confirm: async (title, message) => { assert.ok(message.includes(path)); return false; } };
  await assert.rejects(run({ path }), /declined/);
  assert.equal(upload.mock.callCount(), 0);
  ctx.ui.confirm = async () => true;
  const receipt = await run({ path });
  assert.equal(upload.mock.callCount(), 1);
  const { source_ref } = JSON.parse(receipt.content[0].text.split('\n')[0]);
  assert.ok(source_ref && source_ref !== 'ref');
  assert.doesNotMatch(JSON.stringify(receipt), /YWJj/);
  const payload = { model: model.id, input: [{ type: 'function_call_output', call_id: 'call_1', output: receipt.content[0].text }] };
  const hook = events.before_provider_request;
  const initial = await hook({ payload }, ctx);
  assert.equal(initial.input[0].output[1].type, 'input_audio');
  events.message_end({ message: { role: 'assistant', stopReason: 'error',
    errorMessage: 'Audio processing is temporarily unavailable. Please try again.' } });
  events.turn_start();
  assert.deepEqual(await hook({ payload }, ctx), initial);
  assert.equal(upload.mock.callCount(), 1);
  assert.equal(await hook({ payload: { ...payload, model: 'other' } }, ctx), undefined);
  pi.block = true;
  assert.equal(await hook({ payload }, ctx), undefined);
  pi.block = false;
  const original = ctx.modelRegistry.getApiKeyAndHeaders;
  for (const change of [{ apiKey: token('second') }, { apiKey: token('first', 'B') },
    { apiKey: token('first', 'A', 'B') }, { baseUrl: 'https://example.invalid' }]) {
    ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ...await original(), ...change });
    assert.equal(await hook({ payload }, ctx), undefined);
    await assert.rejects(run({ source_ref }), /account changed|unavailable/);
    assert.equal(view.mock.callCount(), 1);
  }
  ctx.modelRegistry.getApiKeyAndHeaders = original;
  events.agent_settled();
  assert.equal(await hook({ payload }, ctx), undefined);
  await run({ source_ref, cursor: 'p2' });
  assert.equal(view.mock.calls[1].arguments[0].source_ref, 'ref');
  assert.equal(view.mock.calls[1].arguments[0].cursor, 'p2');
  assert.equal(upload.mock.callCount(), 1);
  events.session_shutdown();
  await assert.rejects(run({ source_ref }), /Unknown/);
  ctx.hasUI = false;
  pi.allowed = path;
  await run({ path });
  assert.equal(upload.mock.callCount(), 2);
});

function recoveryFixture(t, session) {
  const fs = require('node:fs');
  const { join } = require('node:path');
  const dir = realpathSync(fs.mkdtempSync(join(require('node:os').tmpdir(), 'pi-resume-')));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const path = join(dir, 'fixture.mp4');
  fs.writeFileSync(path, 'fixture, never sent');
  const { pi, ctx, events, run } = setup(session);
  pi.allowed = path;
  const hosted = require('../tools/pi/video/hosted.js');
  const upload = t.mock.fn(async () => 'sediment://service-private');
  const view = t.mock.fn(async ({ source_ref, start }) => {
    assert.equal(source_ref, 'sediment://service-private');
    if (start === 440) throw new Error('private-service-body https://example.invalid/?sig=secret');
    return [{ type: 'text', text: '{"duration_seconds":20}' }];
  });
  t.mock.method(hosted, 'createClient', () => ({ upload, view }));
  return { pi, ctx, events, run, path, upload, view };
}

async function firstFailure(run, path, scope) {
  let alias;
  await assert.rejects(run({ path, start: 440, end: 495 }), error => {
    assert.match(error.message, /Window \[440, 495\)/);
    assert.match(error.message, scope);
    assert.doesNotMatch(error.stack, /private|secret|sediment|example\.invalid/);
    alias = JSON.parse(error.message.match(/\{"source_ref":"[a-f0-9-]{36}"\}/)[0]).source_ref;
    return true;
  });
  return alias;
}

test('a failed first window returns a usable alias without trusting error text or reuploading', async t => {
  const { run, path, upload } = recoveryFixture(t);
  const source_ref = await firstFailure(run, path, /current process only/);
  await run({ source_ref, start: 2, end: 5 });
  assert.equal(upload.mock.callCount(), 1);
  await assert.rejects(setup().run({ source_ref }), /Unknown video reference/);
});

test('cancellation never forwards caller-supplied abort reasons', async t => {
  const { run, path, view } = recoveryFixture(t);
  const ctrl = new AbortController();
  view.mock.mockImplementation(async () => {
    ctrl.abort(new Error('synthetic-sensitive-reason'));
    throw new DOMException('Video request cancelled.', 'AbortError');
  });
  for (let i = 0; i < 2; i++) {
    await assert.rejects(run({ path }, ctrl.signal), error => {
      assert.equal(error.name, 'AbortError');
      assert.doesNotMatch(error.stack, /synthetic-sensitive-reason/);
      return true;
    });
  }
  assert.equal(view.mock.callCount(), 1);
});

test('approval distinguishes a decline, elapsed timeout and cancellation before any upload', async t => {
  const { pi, ctx, run, path, upload } = recoveryFixture(t);
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  pi.allowed = undefined;
  ctx.hasUI = true;
  const ctrl = new AbortController();
  let elapsed = 1;
  ctx.ui = { confirm: async (_title, _body, { signal, timeout }) => {
    assert.equal(timeout, 300_000);
    now += elapsed;
    if (signal) ctrl.abort(new Error('private cancel reason'));
    return false;
  } };
  await assert.rejects(run({ path }), /Upload declined/);
  elapsed = 300_000;
  await assert.rejects(run({ path }), /Upload confirmation timed out; nothing uploaded. Ask before prompting again\./);
  await assert.rejects(run({ path }, ctrl.signal), { name: 'AbortError', message: 'Video request cancelled.' });
  ctx.ui.confirm = async () => { now += elapsed; throw new Error('private timeout'); };
  await assert.rejects(run({ path }), /Upload confirmation timed out/);
  assert.equal(upload.mock.callCount(), 0);
});

test('approved PUT survives failed finalization and metadata, then becomes a ready alias without another upload', async t => {
  const fs = require('node:fs');
  const { join } = require('node:path');
  const dir = realpathSync(fs.mkdtempSync(join(require('node:os').tmpdir(), 'pi-pending-')));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const path = join(dir, 'a.mp4');
  fs.writeFileSync(path, Buffer.from('000000186674797069736f6d0000020069736f6d6d703432', 'hex'));
  const branch = [];
  const session = { getSessionFile: () => 'test.jsonl', getSessionId: () => 'session', getBranch: () => branch };
  const restart = () => {
    const { pi, run } = setup(session);
    pi.appendEntry = (customType, data) => branch.push({ type: 'custom', customType, data });
    pi.allowed = path;
    return run;
  };
  const windows = process.platform === 'win32';
  let run = restart();
  const url = 'https://files.oaiusercontent.com/private-file?sig=hidden';
  const fresh = url.replace('hidden', 'hidden-renewed');
  const source = 'sediment://private-file';
  const rpc = result => ({ jsonrpc: '2.0', id: 1, result });
  const view = rpc({ content: [head({ duration_seconds: 1 })] });
  const replies = [
    { file_id: 'private-file', upload_url: url }, new Response(null, { status: 201 }),
    new Response('no endpoint', { status: 400 }), { status: 'success', download_url: url },
    rpc({ isError: true, content: [], structuredContent: { error_code: 'INVALID_ARGUMENT' } }),
    { status: 'success', download_url: fresh }, rpc({ content: [], structuredContent: { source_ref: source } }), view, view,
    ...['SOURCE_EXPIRED', 'SOURCE_NOT_FOUND'].map(error_code => rpc({ isError: true, content: [], structuredContent: { error_code } })),
  ];
  const calls = [], paths = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    const params = init.method === 'PUT' ? undefined : JSON.parse(init.body).params;
    calls.push(init.method === 'PUT' ? 'PUT' : params?.name ?? url.split('/').at(-1));
    if (params?.name === 'video_understanding.get_metadata') paths.push(params.arguments.path);
    const reply = replies.shift();
    return reply instanceof Response ? reply : Response.json(reply);
  });
  let source_ref;
  for (const [index, pattern] of [/upload finalization failed/, /get_metadata failed/].entries()) {
    await assert.rejects(run(index ? { source_ref } : { path }), error => {
      assert.match(error.message, pattern);
      assert.doesNotMatch(error.stack, /private-file|oaiusercontent|hidden|sediment/);
      const alias = JSON.parse(error.message.match(/\{"source_ref":"[a-f0-9-]{36}"\}/)[0]).source_ref;
      if (index) assert.equal(alias, source_ref);
      source_ref = alias;
      return true;
    });
    if (windows) {
      assert.equal(branch.length, 1);
      const refs = require('../tools/pi/video/references.js')({});
      const { principal } = require('../tools/pi/video/hosted.js').login(token('first'));
      const entry = await refs.lookup({ sessionManager: session }, principal, source_ref);
      assert.deepEqual(entry.state, { stage: 'uploaded', fileId: 'private-file' });
      run = restart();
    }
  }
  const meta = receipt(await run({ source_ref }));
  assert.equal(meta.source_ref, source_ref);
  assert.equal(meta.reference_saved, windows ? undefined : false);
  if (windows) {
    assert.equal(branch.length, 2);
    branch.reverse();
    await assert.rejects(restart()({ source_ref }), /Unreadable video reference/);
    branch.reverse();
    assert.doesNotMatch(JSON.stringify(branch), /private-file|oaiusercontent|hidden|sediment/);
    run = restart();
  }
  assert.equal(receipt(await run({ source_ref })).duration_seconds, 1);
  for (const code of ['SOURCE_EXPIRED', 'SOURCE_NOT_FOUND']) {
    await assert.rejects(run({ source_ref }), error => {
      assert.ok(error.message.includes(code));
      assert.match(error.message, /Hosted upload expired or missing; a new upload requires fresh approval\./);
      assert.doesNotMatch(error.message, /Do not reupload/);
      return true;
    });
  }
  assert.deepEqual(paths, [url, fresh].map(download_url => ({ file_id: 'private-file', download_url })));
  assert.deepEqual(calls, ['files', 'PUT', 'uploaded', 'uploaded', 'video_understanding.get_metadata',
    'uploaded', 'video_understanding.get_metadata',
    ...Array(4).fill('video_understanding.video_view')]);
});

if (process.platform === 'win32') {
  const references = require('../tools/pi/video/references.js');
  const pending = { stage: 'uploaded', fileId: 'file_test' };
  const ready = { stage: 'ready', ref: 'sediment://test' };
  function branchFixture() {
    const branch = [];
    const session = { getSessionFile: () => 'test.jsonl', getSessionId: () => 'session', getBranch: () => branch };
    const appendEntry = (customType, data) => branch.push({ type: 'custom', customType, data });
    return { branch, session, appendEntry, ctx: { sessionManager: session } };
  }

  test('only uploaded IDs and ready refs can be sealed or restored', async t => {
    const { ctx, appendEntry } = branchFixture();
    const protect = t.mock.fn();
    const refs = references({ appendEntry }, protect);
    const invalid = [null, 'ref', {}, { stage: 'other' }, { stage: 'finalized', fileId: 'file_test', download: 'private' },
      { ...pending, download_url: 'private' }, { ...pending, fileId: '../other' },
      { stage: 'ready' }, { ...ready, ref: ' ' }, { ...ready, ref: 'https://example.invalid/?sig=private' }];
    for (const state of invalid) await assert.rejects(refs.remember(ctx, 'p', 'alias', state), /Invalid video reference/);
    assert.equal(protect.mock.callCount(), 0);
    appendEntry('agent-sync.video_view.v2', { alias: 'alias', sealed: 'YWJj' });
    for (const state of invalid) {
      protect.mock.mockImplementationOnce(async () => Buffer.from(JSON.stringify(state)).toString('base64'));
      assert.deepEqual(await refs.lookup(ctx, 'p', 'alias'), { unreadable: true });
    }
  });

  test('a branch change before or during sealing blocks the append and the cache update', async t => {
    const { ctx, appendEntry, branch } = branchFixture();
    const protect = t.mock.fn(async () => 'YWJj');
    const refs = references({ appendEntry }, protect);
    assert.equal(await refs.remember(ctx, 'p', 'alias', pending), true);
    const first = branch.pop();
    await assert.rejects(refs.remember(ctx, 'p', 'alias', ready), /branch changed/);
    assert.equal(protect.mock.callCount(), 1);
    branch.push(first);
    await assert.rejects(references({ appendEntry }, protect).remember(ctx, 'p', 'alias', ready), /branch changed/);
    assert.equal(protect.mock.callCount(), 1);
    protect.mock.mockImplementationOnce(async () => {
      branch.pop();
      return 'ZGVm';
    });
    await assert.rejects(refs.remember(ctx, 'p', 'alias', ready), /branch changed/);
    assert.equal(branch.length, 0);
    branch.push(first);
    assert.equal((await refs.lookup(ctx, 'p', 'alias')).state, pending);
  });

  test('a branch change during unsealing neither returns nor caches the protected state', async t => {
    const { ctx, appendEntry, branch } = branchFixture();
    appendEntry('agent-sync.video_view.v2', { alias: 'alias', sealed: 'YWJj' });
    const [first] = branch;
    const encoded = Buffer.from(JSON.stringify(pending)).toString('base64');
    const protect = t.mock.fn(async () => encoded);
    protect.mock.mockImplementationOnce(async () => {
      branch.pop();
      return encoded;
    });
    const refs = references({}, protect);
    assert.equal(await refs.lookup(ctx, 'p', 'alias'), undefined);
    branch.push(first);
    assert.deepEqual((await refs.lookup(ctx, 'p', 'alias')).state, pending);
    assert.equal(protect.mock.callCount(), 2);
  });

  test('resuming a checkpoint rechecks the branch before finalization, metadata and the first window', async t => {
    const hosted = require('../tools/pi/video/hosted.js');
    const { principal } = hosted.login(token('first'));
    const alias = require('node:crypto').randomUUID();
    const { session, branch, ctx, appendEntry } = branchFixture();
    assert.equal(await references({ appendEntry }).remember(ctx, principal, alias, pending), true);
    const [first] = branch;
    let change;
    const calls = [];
    t.mock.method(globalThis, 'fetch', async url => {
      calls.push(url.split('/').at(-1));
      if (url.endsWith('/uploaded')) {
        if (change === 'metadata') branch.pop();
        return Response.json({ status: 'success', download_url: 'https://files.oaiusercontent.com/file_test?sig=hidden' });
      }
      return Response.json({ jsonrpc: '2.0', id: 1, result: { content: [], structuredContent: { source_ref: ready.ref } } });
    });
    for (change of ['finalize', 'metadata', 'ready']) {
      calls.length = 0;
      branch.splice(0, branch.length, first);
      const { ctx, pi, run } = setup(session);
      const auth = ctx.modelRegistry.getApiKeyAndHeaders;
      let signins = 0;
      ctx.modelRegistry.getApiKeyAndHeaders = async () => {
        if (++signins === 2 && change === 'finalize') branch.pop();
        return auth();
      };
      pi.appendEntry = (...args) => {
        appendEntry(...args);
        if (change === 'ready') branch.pop();
      };
      await assert.rejects(run({ source_ref: alias }), error => {
        assert.match(error.message, /branch or model changed/);
        assert.doesNotMatch(error.message, /Window|hidden/);
        return true;
      });
      assert.deepEqual(calls, change === 'finalize' ? [] : change === 'metadata' ? ['uploaded'] : ['uploaded', 'mcp']);
    }
  });

  test('a legacy sealed string reference retries transient unprotect once, then distinguishes unreadable from absent', async t => {
    const alias = 'alias', principal = 'principal', tag = 'agent-sync.video_view.v1';
    const entry = { type: 'custom', customType: tag, data: { alias, sealed: 'YWJj' } };
    const ctx = { sessionManager: { getSessionFile: () => 'test.jsonl', getSessionId: () => 'session', getBranch: () => [entry] } };
    const protect = t.mock.fn(async () => { throw new Error('private DPAPI failure'); });
    const refs = references({}, protect);
    assert.equal(await refs.lookup(ctx, principal, 'missing'), undefined);
    assert.equal(protect.mock.callCount(), 0);
    assert.deepEqual(await refs.lookup(ctx, principal, alias), { unreadable: true });
    assert.equal(protect.mock.callCount(), 2);
    protect.mock.mockImplementationOnce(async () => { throw new Error('temporary'); });
    protect.mock.mockImplementation(async () => Buffer.from('sediment://old').toString('base64'));
    const loaded = await refs.lookup(ctx, principal, alias);
    assert.deepEqual(loaded.state, { stage: 'ready', ref: 'sediment://old' });
    assert.equal(loaded.saved, true);
    assert.equal(protect.mock.callCount(), 4);
    const entropy = require('node:crypto').createHash('sha256').update(JSON.stringify([tag, 'test.jsonl', 'session', principal, alias])).digest('base64');
    for (const call of protect.mock.calls) assert.deepEqual(call.arguments, [false, 'YWJj', entropy]);
  });

  test('resumes a failed window only from the original protected Pi branch and principal', async t => {
    let branch = [];
    const session = { getSessionFile: () => 'test.jsonl', getSessionId: () => 'session', getBranch: () => branch };
    const { pi, run, path, upload, view } = recoveryFixture(t, session);
    pi.appendEntry = (customType, data) => branch.push({ type: 'custom', customType, data });
    const source_ref = await firstFailure(run, path, /saved session/);
    assert.equal(branch.length, 1);
    const serialized = JSON.stringify(branch);
    assert.doesNotMatch(serialized, /sediment:|service-private|fixture\.mp4|test\.|"first"|\.signature/);
    const [entry] = JSON.parse(serialized);
    const restored = setup(session);
    await restored.run({ source_ref, start: 0 });
    branch = [];
    await assert.rejects(restored.run({ source_ref }), /Unknown video reference/);
    branch = [entry, entry];
    await assert.rejects(setup(session).run({ source_ref }), /Unknown video reference/);
    branch = [entry];
    for (const change of [{ getSessionId: () => 'other' }, { getSessionFile: () => 'other.jsonl' }]) {
      await assert.rejects(setup({ ...session, ...change }).run({ source_ref }), /Unreadable video reference/);
    }
    const switched = setup(session);
    switched.ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('first', 'B') });
    await assert.rejects(switched.run({ source_ref }), /Unreadable video reference/);
    branch = [{ ...entry, data: { ...entry.data, sealed: 'AAAA' + entry.data.sealed.slice(4) } }];
    await assert.rejects(setup(session).run({ source_ref }), /Unreadable video reference/);
    const fake = require('node:crypto').randomUUID();
    branch = [{ ...entry, data: { ...entry.data, alias: fake } }];
    await assert.rejects(setup(session).run({ source_ref: fake }), /Unreadable video reference/);
    assert.equal(upload.mock.callCount(), 1);
    assert.equal(view.mock.callCount(), 2);
  });

  test('failure to persist keeps the alias usable only in memory', async t => {
    const session = { getSessionFile: () => 'test.jsonl', getSessionId: () => 'session', getBranch: () => [] };
    const { pi, run, path, upload } = recoveryFixture(t, session);
    pi.appendEntry = t.mock.fn(() => { throw new Error('private persistence error'); });
    const source_ref = await firstFailure(run, path, /current process only/);
    assert.equal(pi.appendEntry.mock.callCount(), 1);
    assert.equal(receipt(await run({ source_ref })).reference_saved, false);
    await assert.rejects(setup(session).run({ source_ref }), /Unknown video reference/);
    assert.equal(upload.mock.callCount(), 1);
  });
}

test('oversize courses must be split before confirmation, even with CLI preapproval', async t => {
  const { ctx, pi, run, path, upload } = recoveryFixture(t);
  ctx.hasUI = true;
  ctx.ui = { confirm: t.mock.fn(assert.fail) };
  t.mock.method(require('node:fs/promises'), 'lstat', async () => ({ isFile: () => true, size: 512 * 1024 * 1024 + 1 }));
  for (const allowed of [undefined, path]) {
    pi.allowed = allowed;
    await assert.rejects(run({ path }), /512 MiB.*Split/);
  }
  assert.equal(ctx.ui.confirm.mock.callCount(), 0);
  assert.equal(upload.mock.callCount(), 0);
});

const text = text => ({ type: 'text', text });
const head = meta => text(JSON.stringify(meta));
const image = { type: 'image', mimeType: 'image/png', data: 'AQID' };
const audio = { type: 'audio', mimeType: 'audio/wav', data: 'BAU=' };
const receipt = result => JSON.parse(result.content[0].text.split('\n')[0]);
const output = (result, call_id = 'call_1') => ({ type: 'function_call_output', call_id, output: result.content[0].text });

test('source cadence uses only native metadata; pages and exact A/V labels reach one authorized result', async t => {
  const { ctx, events, run, path, upload, view } = recoveryFixture(t);
  const common = { duration_seconds: 2, video_duration_seconds: 2, source_fps: 12, width: 320, height: 180,
    window_seconds: [0, 1.5], has_audio: true, timestamp_basis: 'research_fps_grid' };
  const frames = Array.from({ length: 18 }, (_, i) => [text('Frame at ' + (i / 12).toFixed(9) + ' seconds.'), image]).flat();
  const sound = text('Audio [0.000s, 1.500s]');
  const replies = [
    [head({ source_fps: 12 })],
    [head({ ...common, frame_count: 12, audio_status: 'pending', next_cursor: 'page-2' }), ...frames.slice(0, 24)],
    [head({ ...common, frame_count: 6, audio_status: 'present', next_cursor: null }), ...frames.slice(24), sound, audio],
  ];
  view.mock.mockImplementation(async () => replies.shift());
  const result = await run({ path, start: 0, end: 1.5, fps: 'source', resolution: 180 });
  const source_ref = 'sediment://service-private';
  const actual = { source_ref, start: 0, end: 1.5, fps: 12, resolution: 180, modalities: ['frames', 'audio'] };
  assert.deepEqual(view.mock.calls.map(c => c.arguments[0]), [
    { source_ref, modalities: [] }, { ...actual, cursor: undefined }, { ...actual, cursor: 'page-2' },
  ]);
  assert.equal(upload.mock.callCount(), 1);
  assert.doesNotMatch(JSON.stringify(result), /page-2|sediment|service-private|test\.|AQID|BAU=|Frame at|Audio \[/);
  const meta = receipt(result);
  assert.equal(meta.frame_count, 18);
  assert.equal(meta.next_cursor, null);
  assert.equal(meta.timestamp_basis, 'research_fps_grid');
  assert.equal(meta.coverage.partial, false);
  assert.equal(meta.coverage.pages, 2);
  assert.equal(meta.coverage.resolved_fps, 12);
  assert.equal(meta.coverage.frames.first_seconds, 0);
  assert.equal(meta.coverage.frames.last_seconds, 1.416666667);
  assert.ok(Math.abs(meta.coverage.frames.max_gap_seconds - 1 / 12) < 1e-9);
  assert.equal(meta.coverage.frames.grid_gaps, 0);
  assert.equal(meta.coverage.frames.source_frames_verified, false);
  assert.deepEqual(meta.coverage.audio.intervals_seconds, [[0, 1.5]]);
  assert.equal(meta.coverage.audio.status, 'present');
  const payload = { model: model.id, input: [output(result)] };
  const restored = await events.before_provider_request({ payload }, ctx);
  assert.deepEqual(restored.input[0].output, [
    { type: 'input_text', text: JSON.stringify(meta) },
    ...frames.map(item => item.type === 'text' ? { type: 'input_text', text: item.text }
      : { type: 'input_image', detail: 'auto', image_url: 'data:image/png;base64,AQID' }),
    { type: 'input_text', text: sound.text }, { type: 'input_audio', audio_url: 'data:audio/wav;base64,BAU=' },
  ]);
});

test('invalid source requests fail before upload; unknown native rates preserve the approved alias', async t => {
  const { run, path, upload, view } = recoveryFixture(t);
  for (const args of [{ fps: 'source' }, { fps: 'source', modalities: ['audio'], end: 5 }, { auto_page: true }]) {
    await assert.rejects(run({ path, ...args }), /requires/);
  }
  assert.equal(upload.mock.callCount(), 0);
  let source_ref;
  for (const source_fps of [undefined, 0, -1, '30', 60.01]) {
    view.mock.mockImplementation(async () => [head({ source_fps })]);
    const source = source_ref ? { source_ref } : { path };
    await assert.rejects(run({ ...source, end: 1, fps: 'source' }), error => {
      assert.match(error.message, /source_fps.*No media delivered/);
      source_ref = JSON.parse(error.message.match(/\{"source_ref":"[a-f0-9-]{36}"\}/)[0]).source_ref;
      return true;
    });
  }
  assert.equal(upload.mock.callCount(), 1);
  assert.equal(view.mock.callCount(), 5);
  assert.ok(view.mock.calls.every(c => c.arguments[0].modalities.length === 0));
});

test('every page including after a metadata probe rechecks login, route, session and cancellation', async t => {
  const session = { getSessionId: () => 'initial', getSessionFile: () => undefined };
  const { ctx, pi, events, run, path, view } = recoveryFixture(t, session);
  const getAuth = ctx.modelRegistry.getApiKeyAndHeaders;
  for (const change of [
    () => { ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('first', 'B') }); },
    () => { ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ...await getAuth(), baseUrl: 'https://wrong.invalid' }); },
    () => { ctx.modelRegistry.getApiKeyAndHeaders = async () => { throw new Error('private-login-error'); }; },
    () => { ctx.model.id = 'other'; },
    () => { ctx.model.baseUrl = 'https://wrong.invalid'; },
    () => { ctx.sessionManager = { ...session, getSessionId: () => 'other' }; },
    () => { pi.block = true; },
    ctrl => { ctrl.abort(new Error('private-cancellation')); },
    () => { events.session_shutdown(); },
  ]) {
    const ctrl = new AbortController();
    const count = view.mock.callCount();
    const probe = count % 2 === 0;
    view.mock.mockImplementation(async () => {
      change(ctrl);
      return probe ? [head({ source_fps: 30 })] : [head({ next_cursor: 'later' }), image];
    });
    await assert.rejects(run({ path, end: 1, fps: probe ? 'source' : 1 }, ctrl.signal), error => {
      assert.match(error.message, /changed|cancelled/);
      assert.doesNotMatch(error.message, /private-|AQID|sediment/);
      return true;
    });
    assert.equal(view.mock.callCount(), count + 1);
    ctx.modelRegistry.getApiKeyAndHeaders = getAuth;
    ctx.sessionManager = session;
    ctx.model = { ...model };
    pi.block = false;
    assert.equal(await events.before_provider_request({ payload: { model: model.id, input: [] } }, ctx), undefined);
  }
});

test('video calls share one turn budget, not an additional replay token cap', async t => {
  const { ctx, events, run, path, view } = recoveryFixture(t);
  view.mock.mockImplementation(async () => [head({}), ...Array(56).fill(image)]);
  const old = await run({ path, end: 60 }, undefined, 'first');
  const args = { source_ref: receipt(old).source_ref, end: 60 };
  await assert.rejects(run(args, undefined, 'sibling'), /budget/);
  events.turn_start();
  const fresh = await run(args, undefined, 'second');
  const payload = { model: model.id, input: [output(old, 'first'), output(fresh, 'second')] };
  const { input } = await events.before_provider_request({ payload }, ctx);
  assert.equal(input[0].output.length, 57);
  assert.equal(input[1].output.length, 57);
});

test('144 small images with audio fit one batch; a forced split retains the entire first return', async t => {
  const { ctx, events, run, path, view } = recoveryFixture(t);
  const common = { duration_seconds: 12, source_fps: 12, width: 320, height: 180, frame_count: 12,
    window_seconds: [0, 12], has_audio: true, timestamp_basis: 'research_fps_grid' };
  view.mock.mockImplementation(async ({ cursor = '0', modalities }) => {
    if (!modalities.length) return [head({ source_fps: 12 })];
    const page = Number(cursor);
    const frames = Array.from({ length: 12 }, (_, i) =>
      [text('Frame at ' + (page + i / 12).toFixed(9) + ' seconds.'), image]).flat();
    return page === 11
      ? [head({ ...common, next_cursor: null, audio_status: 'present' }), ...frames, text('Audio [0.000s, 12.000s]'), audio]
      : [head({ ...common, next_cursor: String(page + 1), audio_status: 'pending' }), ...frames];
  });
  const args = { fps: 'source', resolution: 180, end: 12 };
  ctx.getContextUsage = () => ({ contextWindow: 128000, tokens: 20000 });
  const full = await run({ path, ...args });
  const { source_ref, coverage } = receipt(full);
  assert.equal(coverage.pages, 12);
  assert.equal(coverage.frames.count, 144);
  assert.equal(coverage.audio.status, 'present');
  assert.equal(coverage.partial, false);
  events.agent_settled();
  ctx.getContextUsage = () => ({ contextWindow: 128000, tokens: 78000 });
  const first = await run({ source_ref, ...args }, undefined, 'first');
  const { next_cursor: cursor, coverage: partial } = receipt(first);
  assert.equal(partial.frames.count, 96);
  assert.equal(partial.stop, 'context_budget');
  assert.equal(partial.audio.status, 'pending');
  assert.equal(partial.partial, true);
  assert.equal(cursor, '8');
  events.turn_start();
  const last = await run({ source_ref, ...args, cursor }, undefined, 'last');
  assert.equal(receipt(last).coverage.frames.count, 48);
  assert.equal(receipt(last).coverage.continued, true);
  assert.equal(receipt(last).next_cursor, null);
  const payload = { model: model.id, input: [output(first, 'first'), output(last, 'last')] };
  const { input } = await events.before_provider_request({ payload }, ctx);
  const all = input.flatMap(item => item.output);
  assert.equal(all.filter(block => block.type === 'input_image').length, 144);
  const labels = all.filter(item => item.text?.startsWith('Frame at ')).map(item => item.text);
  assert.deepEqual(labels, Array.from({ length: 144 }, (_, i) => 'Frame at ' + (i / 12).toFixed(9) + ' seconds.'));
  assert.equal(all.at(-1).type, 'input_audio');
});

test('when replay bytes fill, retire only the oldest prior attachments to their text receipt', async t => {
  const { ctx, events, run, path, view } = recoveryFixture(t);
  const large = { ...image, data: 'A'.repeat(1024 * 1024) };
  view.mock.mockImplementation(async () => [head({}), ...Array(13).fill(large)]);
  const input = [];
  let source = { path };
  for (const id of ['a', 'b', 'c', 'd']) {
    events.turn_start();
    const result = await run({ ...source, end: 10 }, undefined, id);
    input.push(output(result, id));
    source = { source_ref: receipt(result).source_ref };
  }
  const payload = { model: model.id, input };
  const replay = await events.before_provider_request({ payload }, ctx);
  assert.match(replay.input[0].output, /No media is available.*retire/);
  assert.deepEqual(replay.input.slice(1).map(item => item.output.length), [14, 14, 14]);
  const live = replay.input.slice(1).map(item => JSON.parse(item.output[0].text));
  assert.deepEqual(live.map(header => header.retired_prior_media_results), [undefined, undefined, 1]);
});

test('a partial page result requires final verification and replays only authorized earlier media', async t => {
  const hosted = require('../tools/pi/video/hosted.js');
  const createClient = hosted.createClient;
  const { ctx, events, run, path, view, upload, pi } = recoveryFixture(t);
  const ctrl = new AbortController();
  let change;
  view.mock.mockImplementation(async ({ cursor, ...params }) => {
    if (!cursor) return [head({ next_cursor: 'private-cursor' }), text('0s'), image];
    change?.();
    return createClient({ token: token('first'), fetch: async () => Response.json({ jsonrpc: '2.0', id: 1,
      result: { isError: true, structuredContent: { error_code: 'TIMEOUT' }, content: [] } }) }).view({ cursor, ...params });
  });
  const result = await run({ path, end: 2, fps: 1 });
  const { source_ref, coverage } = receipt(result);
  assert.equal(coverage.failed_page, 2);
  assert.equal(coverage.partial, true);
  assert.doesNotMatch(JSON.stringify(result), /private|sediment|AQID/);
  const payload = { model: model.id, input: [output(result)] };
  const { input } = await events.before_provider_request({ payload }, ctx);
  assert.deepEqual(JSON.parse(input[0].output[0].text), receipt(result));
  assert.equal(input[0].output.at(-1).type, 'input_image');
  events.agent_settled();
  const auth = ctx.modelRegistry.getApiKeyAndHeaders;
  for (change of [
    () => { ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('other') }); },
    () => { pi.block = true; }, () => { ctx.model.id = 'other'; }, () => { events.agent_settled(); },
    () => { ctrl.abort(new Error('private-reason')); },
  ]) {
    await assert.rejects(run({ source_ref, end: 2 }, ctrl.signal), error => {
      assert.match(error.message, /changed|cancelled/);
      assert.doesNotMatch(error.stack, /private|sediment|AQID/);
      return true;
    });
    pi.block = false;
    ctx.model = { ...model };
    ctx.modelRegistry.getApiKeyAndHeaders = auth;
    assert.equal(await events.before_provider_request({ payload }, ctx), undefined);
  }
  assert.equal(view.mock.callCount(), 12);
  assert.equal(upload.mock.callCount(), 1);
});

test('a reset on page two replays page one only when no denial arrived', async t => {
  const { createClient } = require('../tools/pi/video/hosted.js');
  const { ctx, events, run, path, view } = recoveryFixture(t);
  const nested = (text, isError = true) => '{"result":{"isError":' + isError +
    ',"content":[{"type":"text","text":' + JSON.stringify(text).slice(0, -1);
  for (const [start, body, denied, status = 200] of [
    [398, '{"text":"Frame at 403 seconds."', false],
    [398, '{"text":"Frame at 403 sec', false],
    [398, '{"text":"Audio [403.000s, ', false],
    [398, nested('{"window_seconds":[398,403],"next_cur', false), false],
    [398, '{"result":{"structuredContent":{"window_seconds":[398,403]},"content":[{"type":"image","data":"AAAA', false],
    [398, '{"height":403', false],
    [398, '{"policy_denied":false', false],
    [398, '{"policy_denied":true', true],
    [398, nested('{"message":"Upload failed\\nforbidden'), true],
    [398, nested('{"message":"Upload failed\\n403'), true],
    [398, nested('{"message":"Forbid\\u0064en'), true],
    [398, nested('{"message":"Forbid\\u0064en"}'), true],
    [398, 'data: ' + nested('{"message":"Upload failed\\nforbidden'), true],
    [398, nested('{"message":"Upload failed\\n403'), true, 500],
    [446, '{"text":"Frame at 451 seconds."', false],
    [398, '{"error":"Upload failed\\nforbidden', true],
    [446, '{"msg":"err\\n403', true],
    [398, 'Access denied by content policy', true],
  ]) {
    const fetch = t.mock.fn(async () => new Response(new ReadableStream({
      start(controller) { controller.enqueue(Buffer.from(body)); },
      pull(controller) { controller.error(new Error('private-reset')); },
    }, { highWaterMark: 0 }), { status }));
    const client = createClient({ token: token('first'), fetch });
    view.mock.mockImplementation(async params => params.cursor ? client.view(params)
      : [head({ next_cursor: 'private-cursor' }), text(start + 's'), image]);
    const request = run({ path, start, end: start + 10 });
    if (denied) {
      await assert.rejects(request, /restricted: .*do not retry.*Page 2.*No media delivered/);
      assert.equal(await events.before_provider_request({ payload: { model: model.id, input: [] } }, ctx), undefined);
    } else {
      const result = await request;
      assert.equal(receipt(result).coverage.error_kind, 'technical');
      assert.equal(receipt(result).coverage.failed_page, 2);
      const payload = { model: model.id, input: [output(result)] };
      const { input } = await events.before_provider_request({ payload }, ctx);
      assert.equal(input[0].output.at(-1).type, 'input_image');
    }
    assert.equal(fetch.mock.callCount(), 1);
    events.agent_settled();
  }
});

test('ambiguous later errors discard all media, report the failed page and keep the alias', async t => {
  const { ctx, events, run, path, view, upload } = recoveryFixture(t);
  view.mock.mockImplementation(async ({ cursor }) => {
    if (cursor) throw new Error('private-error https://example.invalid/?sig=secret');
    return [head({ next_cursor: 'internal-later' }), image];
  });
  let source_ref;
  await assert.rejects(run({ path, end: 4 }), error => {
    assert.match(error.message, /failed.*Window \[0, 4\).*No media delivered/);
    assert.match(error.message, /page 2/i);
    assert.doesNotMatch(error.message, /internal-later|AQID|private-error|secret/);
    source_ref = JSON.parse(error.message.match(/\{"source_ref":"[a-f0-9-]{36}"\}/)[0]).source_ref;
    return true;
  });
  assert.equal(await events.before_provider_request({ payload: { model: model.id, input: [] } }, ctx), undefined);
  await run({ source_ref, auto_page: false, end: 4 });
  assert.equal(upload.mock.callCount(), 1);
});

test('replacing the file while the dialog is open blocks even the first network request', async t => {
  const fs = require('node:fs');
  const { join } = require('node:path');
  const dir = realpathSync(fs.mkdtempSync(join(require('node:os').tmpdir(), 'pi-approval-')));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const path = join(dir, 'a.mp4');
  const header = Buffer.from('000000186674797069736f6d0000020069736f6d6d703432', 'hex');
  fs.writeFileSync(path, header);
  const { ctx, run } = setup();
  ctx.hasUI = true;
  const fetch = t.mock.method(globalThis, 'fetch', assert.fail);
  ctx.ui = { confirm: async () => {
    fs.renameSync(path, join(dir, 'original.mp4'));
    fs.writeFileSync(path, header);
    return true;
  } };
  await assert.rejects(run({ path }), /changed before upload/);
  assert.equal(fetch.mock.callCount(), 0);
  ctx.ui.confirm = async () => {
    ctx.modelRegistry.getApiKeyAndHeaders = async () => ({ ok: true, apiKey: token('first', 'B', 'B') });
    return true;
  };
  await assert.rejects(run({ path }), /account changed during approval/);
  assert.equal(fetch.mock.callCount(), 0);
});
