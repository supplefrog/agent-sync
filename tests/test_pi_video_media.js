'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { makeResult, injectMedia } = require('../tools/pi/video/media.js');

const ref = 'sediment://file_test';
const modalities = ['frames', 'audio'];
const text = text => ({ type: 'text', text });
const metadata = { duration_seconds: 7, window_seconds: [1, 3], next_cursor: 'continue' };
const head = text(JSON.stringify(metadata));
const image = { type: 'image', mimeType: 'image/png', data: 'AQID' };
const audio = { type: 'audio', mimeType: 'audio/wav', data: 'BAU=' };
const blocks = [head, text('1s'), image, text('Audio [1s, 3s]'), audio, text('2s'),
  { ...image, mimeType: 'image/jpeg', data: 'Bg==' }];
function result(toolCallId = 'call_A|fc_1', page = blocks, requested = modalities) {
  return { role: 'toolResult', toolName: 'video_view', isError: false, toolCallId,
    ...makeResult(page, ref, requested) };
}
const placeholder = msg => ({ type: 'function_call_output', call_id: msg.toolCallId.split('|')[0],
  output: msg.content[0].text });

test('Pi sees metadata and a warning, never media or labels in content', () => {
  const { content, details } = makeResult(blocks, ref, modalities);
  assert.deepEqual(content, [text(content[0].text)]);
  assert.deepEqual(JSON.parse(content[0].text.split('\n')[0]), { source_ref: ref, ...metadata });
  assert.match(content[0].text, /Receipt only\. No media is available here/);
  assert.doesNotMatch(content[0].text, /AQID|BAU=|Bg==|Audio \[|data:|base64/);
  assert.deepEqual(details.blocks, blocks);
});

test('only the retired result keeps the receipt warning when the same window is revisited', () => {
  const retired = result('old'), live = result('new');
  const { input } = injectMedia({ input: [placeholder(retired), placeholder(live)] }, [live]);
  assert.match(input[0].output, /Receipt only\. No media is available here/);
  assert.match(input[0].output, /Never infer .* from this receipt/);
  assert.match(input[0].output, /Before comparing, revisit .*approved source_ref.*do not reupload/i);
  assert.deepEqual(input[1].output.filter(block => block.type !== 'input_text').map(block => block.type),
    ['input_image', 'input_audio', 'input_image']);
  assert.doesNotMatch(JSON.stringify(input[1].output), /Receipt only|No media is available|reupload/);
});

test('replays interleaved frames, audio and labels in place, once, after a session round trip', () => {
  const msg = JSON.parse(JSON.stringify(result()));
  const call = { type: 'function_call', name: 'video_view', call_id: 'call_A', id: 'fc_1' };
  const other = { ...placeholder(msg), call_id: 'call_B' };
  const payload = { model: 'test', input: [call, other, placeholder(msg)] };
  const restored = injectMedia(payload, [msg]);
  assert.deepEqual(restored, { model: 'test', input: [call, other, {
    type: 'function_call_output', call_id: 'call_A', output: [
      { type: 'input_text', text: JSON.stringify({ source_ref: ref, ...metadata }) },
      { type: 'input_text', text: '1s' },
      { type: 'input_image', detail: 'auto', image_url: 'data:image/png;base64,AQID' },
      { type: 'input_text', text: 'Audio [1s, 3s]' },
      { type: 'input_audio', audio_url: 'data:audio/wav;base64,BAU=' },
      { type: 'input_text', text: '2s' },
      { type: 'input_image', detail: 'auto', image_url: 'data:image/jpeg;base64,Bg==' },
    ],
  }] });
  assert.deepEqual(payload.input[2], placeholder(msg));
  assert.equal(injectMedia(restored, [msg]), undefined);
  assert.deepEqual(injectMedia(payload, [msg]), restored);
});

test('parallel calls match by ID, not position; metadata-only and pending pages stay text', () => {
  const a = result('a', [head, text('1s'), image], ['frames']);
  const b = result('b', [head, text('Audio'), audio], ['audio']);
  const payload = { input: [placeholder(b), placeholder(a)] };
  const { input } = injectMedia(payload, [a, b]);
  assert.deepEqual(input.map(item => item.output.at(-1).type), ['input_audio', 'input_image']);
  for (const request of [[], ['audio']]) {
    const pending = result('pending', [head], request);
    assert.match(pending.content[0].text, /next_cursor/);
    assert.match(pending.content[0].text, request.length ? /No media returned/ : /Metadata-only request/);
    assert.doesNotMatch(pending.content[0].text, /retire|evict|revisit/i);
    if (request.length) assert.match(pending.content[0].text, /Continue with next_cursor/);
    assert.equal(injectMedia({ input: [placeholder(pending)] }, [pending]), undefined);
  }
});

test('ignores wrong or ambiguous calls, failures, non-Pi placeholders and missing branch results', () => {
  const msg = result();
  const item = placeholder(msg);
  const call = { type: 'function_call', name: 'video_view', call_id: item.call_id };
  for (const messages of [[], [result('other')], [msg, result('call_A|fc_2')],
    ...[{ role: 'user' }, { toolName: 'read' }, { isError: true }, { isError: undefined },
      { details: {} }, { content: [text('edited')] }].map(change => [{ ...msg, ...change }])]) {
    assert.equal(injectMedia({ input: [item] }, messages), undefined);
  }
  for (const input of [null, [item, item], [{ ...call, name: 'read' }, item],
    [{ ...call, id: 'fc_2' }, item], [{ ...item, type: 'custom_tool_call_output' }],
    [{ ...item, output: item.output + ' ' }], [{ ...item, output: [text(item.output)] }]]) {
    assert.equal(injectMedia({ input }, [msg]), undefined);
  }
});

test('rejects malformed service results and unrequested modalities', () => {
  for (const page of [[], [image], [text('invalid')], [text('null')], [text('[]')],
    [text('{"source_ref":"unrelated"}')]]) {
    assert.throws(() => makeResult(page, ref, modalities), /metadata/);
  }
  assert.throws(() => makeResult(blocks, ref, ['frames']), /unrequested/);
  assert.throws(() => makeResult(blocks, ref, []), /unrequested/);
});

test('validates MIME and inline base64 both at receipt and on replay, never forwarding arbitrary URLs', () => {
  for (const bad of [null, text(3), { ...image, mimeType: 'image/svg+xml' },
    { ...audio, mimeType: 'image/png' }, { ...image, mimeType: 'image/png;foo,https://invalid' },
    { ...image, data: 'https://invalid/' }, { ...audio, data: '' }, { ...audio, data: 'AA=A' },
    { type: 'input_image', image_url: 'https://invalid/' }]) {
    assert.throws(() => makeResult([head, bad], ref, modalities), /media block/);
    const msg = result();
    msg.details.blocks[2] = bad;
    assert.equal(injectMedia({ input: [placeholder(msg)] }, [msg]), undefined);
  }
  const msg = result();
  msg.details.blocks[2].image_url = 'https://invalid/';
  const payload = { input: [placeholder(msg)] };
  assert.equal(injectMedia(payload, [msg]).input[0].output[2].image_url, 'data:image/png;base64,AQID');
  msg.details.blocks[2].data = 'BAUG';
  assert.equal(injectMedia(payload, [msg]), undefined, 'cannot swap media under identical metadata');
});
