'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { realpathSync } = require('node:fs');
const register = require('../tools/pi/video');
const model = { provider: 'openai-codex', api: 'openai-codex-responses', id: 'gpt-6.3-astra',
  baseUrl: 'https://chatgpt.com/backend-api', input: ['text', 'image'] };

function token(account, user = 'A', sub = 'A') {
  const claims = { sub, 'https://api.openai.com/auth': { chatgpt_account_id: account, chatgpt_user_id: user } };
  return 'test.' + Buffer.from(JSON.stringify(claims)).toString('base64url') + '.test';
}

function setup() {
  const events = {};
  const pi = {
    on: (name, callback) => { events[name] = callback; },
    registerFlag: (name, flag) => { pi.flag = { name, ...flag }; },
    registerTool: tool => { pi.tool = tool; },
    getSettings: () => ({ images: { blockImages: pi.block } }),
    getFlag: name => name === pi.flag.name && pi.allowed,
  };
  register(pi);
  const ctx = { cwd: process.cwd(), model: { ...model }, hasUI: false,
    modelRegistry: { isUsingOAuth: () => true, getApiKeyAndHeaders: async () => ({ ok: true, apiKey: token('first') }) } };
  const run = args => pi.tool.execute('call_1|fc_a', args, undefined, undefined, ctx);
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
  const view = t.mock.fn(async () => [{ type: 'text', text: '{"next_cursor":"p2"}' },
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
  assert.equal((await hook({ payload }, ctx)).input[0].output[1].type, 'input_audio');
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
