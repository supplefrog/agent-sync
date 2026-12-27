'use strict';

// Pi loads this declaration at startup. No provider I/O, media code or model prompt until use.
const name = 'video_view';
const parameters = {
  type: 'object', additionalProperties: false,
  properties: {
    path: { type: 'string', minLength: 1, description: 'Local MP4 or WebM. Uploads the whole file to OpenAI after approval.' },
    source_ref: { type: 'string', minLength: 1, description: 'Reuse the alias from an earlier result or window error in this session instead of path.' },
    start: { type: 'number', minimum: 0, description: 'Inclusive seconds.' },
    end: { type: 'number', exclusiveMinimum: 0, description: 'Exclusive seconds.' },
    fps: { type: 'number', exclusiveMinimum: 0, maximum: 60 },
    resolution: { type: 'integer', minimum: 16, maximum: 2048, description: 'Short side in pixels.' },
    modalities: { type: 'array', items: { type: 'string', enum: ['frames', 'audio'] }, description: 'Default both. [] for metadata only.' },
    cursor: { type: 'string', minLength: 1, description: 'next_cursor, with source_ref and otherwise identical parameters.' },
  },
};

// A protocol capability check, not a model selection. No routing or API key fallback.
const endpoint = 'https://chatgpt.com/backend-api';
function supported(pi, ctx) {
  const m = ctx.model;
  return m?.provider === 'openai-codex' && m.api === 'openai-codex-responses' &&
    m.id === 'gpt-6.3-astra' && m.baseUrl === endpoint && m.input.includes('image') &&
    ctx.modelRegistry.isUsingOAuth(m) && !pi.getSettings().images?.blockImages;
}

async function identity(pi, ctx) {
  const model = ctx.model;
  const auth = await ctx.modelRegistry.getApiKeyAndHeaders(model);
  if (!auth.ok || !auth.apiKey || (auth.baseUrl && auth.baseUrl !== endpoint) || !supported(pi, ctx)) {
    throw new Error('OpenAI Codex sign-in unavailable.');
  }
  return { token: auth.apiKey, principal: require('./hosted.js').login(auth.apiKey).principal };
}

module.exports = function video(pi) {
  pi.registerFlag('video-upload', { type: 'string', description: 'Preapprove one absolute MP4/WebM path for upload to OpenAI in this process.' });
  let sources;
  let owner;
  let pages = [];
  pi.on('agent_settled', () => { pages = []; });
  pi.on('session_shutdown', () => { sources = undefined; pages = []; owner = undefined; });
  pi.on('tool_call', event => {
    if (event.toolName === name && event.parentToolCallId) {
      return { block: true, reason: 'Call video_view directly after tool_search. Nested calls cannot deliver native audio.' };
    }
  });
  pi.on('before_provider_request', async ({ payload }, ctx) => {
    if (!pages.length || !supported(pi, ctx) || payload?.model !== ctx.model.id) return;
    const current = await identity(pi, ctx).catch(() => undefined);
    if (!current || current.principal !== owner) return;
    return require('./media.js').injectMedia(payload, pages);
  });
  pi.registerTool({
    name, label: 'Native video', parameters, exposure: 'deferred', executionMode: 'sequential',
    annotations: { readOnlyHint: true, openWorldHint: true },
    description: 'Native video understanding with timestamped frames and actual audio via OpenAI Codex. Uploads the whole MP4/WebM, never use for offline-only work. Call directly, not in codemode. Supply path once, then source_ref, including after a failed window. Never reupload to recover a read error. Select windows and fps; follow next_cursor for remaining media. Report missing coverage. Never bypass an upload denial.',
    async execute(toolCallId, args, signal, _update, ctx) {
      if (!supported(pi, ctx)) throw new Error('Native video requires the ChatGPT Codex Astra route with images enabled.');
      const { path, source_ref, start, end, fps, resolution, cursor, modalities = ['frames', 'audio'] } = args;
      if ((path === undefined) === (source_ref === undefined) || (cursor && !source_ref)) {
        throw new Error('Use path for a new video or source_ref for a previous upload. Paging requires source_ref.');
      }
      if (source_ref !== undefined && !/^[0-9a-f-]{36}$/.test(source_ref)) throw new Error('Unknown video reference in this session.');
      if (end !== undefined && end <= (start ?? 0)) throw new Error('end must be after start.');
      checkCancellation(signal);
      const signedIn = await identity(pi, ctx);
      if (owner && owner !== signedIn.principal) throw new Error('Codex account changed. Start a new video session.');
      const file = path === undefined ? undefined : await approve(pi, ctx, path, signal);
      checkCancellation(signal);
      const auth = file ? await identity(pi, ctx) : signedIn;
      if (auth.principal !== signedIn.principal) throw new Error('Codex account changed during approval.');
      const { createClient, diagnostic } = require('./hosted.js');
      const client = createClient({ token: auth.token, signal });
      const refs = sources ??= require('./references.js')(pi);
      const alias = source_ref ?? require('node:crypto').randomUUID();
      let ref, saved;
      if (file) {
        ref = await client.upload(file.path, file.stat);
        if (refs !== sources) throw new Error('Video session changed during upload.');
        // Save *before* the first window: a failed read must not strand an approved upload.
        saved = await refs.remember(ctx, auth.principal, alias, ref);
      } else {
        const prior = await refs.lookup(ctx, auth.principal, alias);
        if (!prior) throw new Error('Unknown video reference. Resume the original Pi session, branch and Codex login. No upload attempted.');
        ref = prior.ref;
        saved = !!prior.sealed;
      }
      if (refs !== sources) throw new Error('Video session changed.');
      owner = auth.principal;
      let blocks;
      try {
        blocks = await client.view({ source_ref: ref, start, end, fps, resolution, modalities, cursor });
      } catch (error) {
        checkCancellation(signal);
        throw windowError(alias, saved, start, end, cursor, diagnostic(error));
      }
      checkCancellation(signal);
      if (refs !== sources) throw new Error('Video session changed.');
      let result;
      try { result = require('./media.js').makeResult(blocks, alias, modalities); }
      catch { throw windowError(alias, saved, start, end, cursor, 'Invalid hosted video page.'); }
      const { content, details } = result;
      // Only the receipt reaches Pi's session store. Reattach media to matching calls this run.
      pages.push({ role: 'toolResult', toolCallId, toolName: name, isError: false, content, details });
      return { content, details: undefined };
    },
  });
};

function checkCancellation(signal) {
  if (signal?.aborted) throw new DOMException('Video request cancelled.', 'AbortError');
}

function windowError(alias, saved, start, end, cursor, reason) {
  const from = Number.isFinite(start) ? start : 0;
  const to = Number.isFinite(end) ? end : 'default';
  const scope = saved ? 'saved session' : 'current process only';
  return new Error(`${reason} Window [${from}, ${to}) seconds${cursor ? ' (continued page)' : ''}. ` +
    `No media delivered. Existing upload (${scope}): ${JSON.stringify({ source_ref: alias })}. Do not reupload.`);
}

async function approve(pi, ctx, file, signal) {
  const { isAbsolute, resolve } = require('node:path');
  const { realpath, lstat } = require('node:fs/promises');
  if (/^[\\/]{2}|[\p{Cc}\p{Cf}]/u.test(file) || !/\.(mp4|webm)$/i.test(file)) throw new Error('Expected a local MP4 or WebM path.');
  const path = resolve(ctx.cwd, file);
  const allowed = pi.getFlag('video-upload');
  const preapproved = typeof allowed === 'string' && isAbsolute(allowed) && resolve(allowed) === path;
  if (!preapproved && !ctx.hasUI) throw new Error('Upload requires interactive confirmation or explicit CLI preapproval.');
  const actual = await realpath(path);
  if (actual !== path) throw new Error('Use the exact canonical path, not a link, for an upload.');
  const stat = await lstat(path);
  if (!stat.isFile()) throw new Error('Expected a regular video file.');
  if (!preapproved && await ctx.ui.confirm('Upload video to OpenAI?', `${path}\nThe entire file will be stored on your ChatGPT account, even for a short window. This session can reuse it after resume.`, { signal, timeout: 120000 }) !== true) {
    throw new Error('Upload declined. Stop; do not retry or use another route.');
  }
  return { path, stat };
}
