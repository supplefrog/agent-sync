'use strict';
const { createHash } = require('node:crypto');

// Only these exact service labels can be timestamps rather than diagnostic text.
const frameLabel = /^(?:Frame at (\d+(?:\.\d+)?) seconds\.|(\d+(?:\.\d+)?)s)$/;
const audioLabel = /^Audio \[(\d+(?:\.\d+)?)s,\s*(\d+(?:\.\d+)?)s\]$/;

// Pi serializes content on every route. Only the authorized request hook may unpack details.
function inspectPage(blocks, ref, modalities) {
  if (typeof ref !== 'string' || !ref.trim() || !Array.isArray(modalities) ||
      !modalities.every(m => m === 'frames' || m === 'audio')) {
    throw new Error('Invalid video_view source_ref or modalities.');
  }
  const first = Array.isArray(blocks) && blocks[0];
  let metadata;
  if (first?.type === 'text' && typeof first.text === 'string') {
    try { metadata = JSON.parse(first.text); } catch { /* rejected below */ }
  }
  if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata) ||
      (Object.hasOwn(metadata, 'source_ref') && metadata.source_ref !== ref)) {
    throw new Error('Missing or invalid video_view metadata.');
  }
  let frames = 0, clips = 0;
  const media = [];
  for (const block of blocks.slice(1)) {
    const { type, text, data, mimeType } = block ?? {};
    if (type === 'text' && typeof text === 'string') {
      media.push({ type, text });
      continue;
    }
    const image = type === 'image' && modalities.includes('frames') &&
      ['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(mimeType);
    const audio = type === 'audio' && modalities.includes('audio') &&
      ['audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/mp3', 'audio/flac', 'audio/ogg', 'audio/mp4', 'audio/webm'].includes(mimeType);
    if ((!image && !audio) || typeof data !== 'string' || data.length % 4 !== 0 ||
        !/^[A-Za-z0-9+/]+={0,2}$/.test(data)) {
      throw new Error('Invalid or unrequested video_view media block.');
    }
    if (image) frames++; else clips++;
    media.push({ type, mimeType, data });
  }
  return { metadata, media, frames, clips };
}

function page(blocks, ref, modalities) {
  const { metadata, media, frames, clips } = inspectPage(blocks, ref, modalities);
  const header = JSON.stringify({ source_ref: ref, ...metadata });
  // Bind even pages with identical metadata to their exact labels and bytes, without
  // serializing another full copy of the base64 data. This is not authorization.
  const hash = createHash('sha256').update(JSON.stringify(modalities));
  for (const block of media) {
    if (block.type === 'text') hash.update(JSON.stringify(block.text));
    else hash.update(block.mimeType).update(':').update(block.data).update(';');
  }
  // A live replay replaces the entire placeholder, including this warning.
  const hasMedia = !!(frames || clips);
  const status = metadata.coverage?.stop === 'page_error' ? 'Check coverage before continuing.'
    : hasMedia ? 'Attachments can retire. Before comparing, revisit with the approved source_ref; do not reupload.'
    : !modalities.length ? 'Metadata-only request.'
    : metadata.next_cursor ? 'No media returned on this page. Continue with next_cursor using the same source_ref and settings.'
    : 'No media returned on this page.';
  const summary = `${header}\nvideo_view: ${frames} frames, ${clips} audio clips. ` +
    `Receipt only. No media is available here. Never infer sights or sounds from this receipt. ${status}`;
  const placeholder = hasMedia ? `${summary} [${hash.digest('hex')}]` : summary;
  return { header, placeholder, media, hasMedia };
}

function makeResult(blocks, ref, modalities) {
  const { placeholder, media } = page(blocks, ref, modalities);
  return {
    content: [{ type: 'text', text: placeholder }],
    details: { sourceRef: ref, modalities: [...modalities], blocks: [{ type: 'text', text: blocks[0].text }, ...media] },
  };
}

function restore(message, output) {
  if (message?.toolName !== 'video_view' || message.isError !== false || !message.details ||
      !Array.isArray(message.content) || message.content.length !== 1 || message.content[0]?.type !== 'text' ||
      typeof output !== 'string' || output !== message.content[0].text) return;
  const { blocks, sourceRef, modalities } = message.details;
  let checked;
  try { checked = page(blocks, sourceRef, modalities); } catch { return; }
  if (!checked.hasMedia || checked.placeholder !== output) return;
  return [{ type: 'input_text', text: checked.header }, ...checked.media.map(block => {
    if (block.type === 'text') return { type: 'input_text', text: block.text };
    const url = `data:${block.mimeType};base64,${block.data}`;
    return block.type === 'image' ? { type: 'input_image', detail: 'auto', image_url: url }
      : { type: 'input_audio', audio_url: url };
  })];
}

function injectMedia(payload, messages) {
  if (!Array.isArray(payload?.input) || !Array.isArray(messages)) return;
  // Responses drops the |item_id suffix. Reject collisions rather than guessing a match.
  const results = new Map();
  for (const msg of messages) {
    if (msg?.role !== 'toolResult' || typeof msg.toolCallId !== 'string') continue;
    const [id] = msg.toolCallId.split('|');
    if (id) results.set(id, results.has(id) ? null : msg);
  }
  const outputs = new Map();
  const calls = new Set();
  for (const [index, item] of payload.input.entries()) {
    const id = item?.call_id;
    if (!results.get(id)) continue;
    if (item.type === 'function_call') {
      const [, suffix] = results.get(id).toolCallId.split('|');
      if (calls.has(id) || item.name !== 'video_view' || (suffix && item.id && item.id !== suffix)) results.delete(id);
      calls.add(id);
    } else if (item.type === 'function_call_output') {
      if (outputs.has(id)) results.delete(id);
      outputs.set(id, index);
    }
  }
  let input;
  for (const [id, index] of outputs) {
    const item = payload.input[index];
    const output = restore(results.get(id), item.output);
    if (!output) continue;
    input ??= payload.input.slice();
    input[index] = { ...item, output };
  }
  if (input) return { ...payload, input };
}

module.exports = { frameLabel, audioLabel, inspectPage, makeResult, injectMedia };
