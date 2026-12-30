'use strict';

// Pi loads this declaration at startup. No provider I/O, media code or model prompt until use.
const name = 'video_view';
const parameters = {
  type: 'object', additionalProperties: false,
  properties: {
    path: { type: 'string', minLength: 1, description: 'Local MP4 or WebM. Uploads the whole file to OpenAI after approval.' },
    source_ref: { type: 'string', minLength: 1, description: 'Reuse the alias from a result or error in this session. Resumes unfinished uploads without sending the file again.' },
    start: { type: 'number', minimum: 0, description: 'Inclusive seconds.' },
    end: { type: 'number', exclusiveMinimum: 0, description: 'Exclusive seconds.' },
    fps: { anyOf: [{ type: 'number', exclusiveMinimum: 0, maximum: 60 }, { type: 'string', enum: ['source'] }],
      description: 'Samples per second. For short frame windows with end, source uses native source_fps (up to 60). Research samples are not verified source frames.' },
    auto_page: { type: 'boolean', description: 'With end, follow cursors within resource limits by default. Set false for one page. Without end, one page only.' },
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
  let auth;
  try { auth = await ctx.modelRegistry.getApiKeyAndHeaders(model); } catch { /* Never expose sign-in errors. */ }
  if (!auth?.ok || !auth.apiKey || (auth.baseUrl !== undefined && auth.baseUrl !== endpoint) || !supported(pi, ctx)) {
    throw new Error('OpenAI Codex sign-in unavailable.');
  }
  return { token: auth.apiKey, principal: require('./hosted.js').login(auth.apiKey).principal };
}

function sessionKey(ctx) {
  return JSON.stringify([ctx.sessionManager?.getSessionId(), ctx.sessionManager?.getSessionFile()]);
}

module.exports = function video(pi) {
  pi.registerFlag('video-upload', { type: 'string', description: 'Preapprove one absolute MP4/WebM path for upload to OpenAI in this process.' });
  let sources;
  let owner;
  let pages = [], prior = 0;
  pi.on('turn_start', () => { prior = pages.length; });
  pi.on('agent_settled', () => { pages = []; prior = 0; });
  pi.on('session_shutdown', () => { sources = undefined; pages = []; owner = undefined; prior = 0; });
  pi.on('tool_call', event => {
    if (event.toolName === name && event.parentToolCallId) {
      return { block: true, reason: 'Call video_view directly after tool_search. Nested calls cannot deliver native audio.' };
    }
  });
  pi.on('before_provider_request', async ({ payload }, ctx) => {
    if (!pages.length || !supported(pi, ctx) || payload?.model !== ctx.model.id) return;
    const current = await identity(pi, ctx).catch(() => undefined);
    if (!current || current.principal !== owner) return;
    const session = sessionKey(ctx);
    if (pages.some(page => page.session !== session)) return;
    return require('./media.js').injectMedia(payload, pages);
  });
  pi.registerTool({
    name, label: 'Native video', parameters, exposure: 'deferred', executionMode: 'sequential',
    annotations: { readOnlyHint: true, openWorldHint: true },
    description: 'Native video understanding with timestamped frames and actual audio via OpenAI Codex. Uploads the whole MP4/WebM, never use for offline-only work. Call directly, not in codemode. Supply path once, then source_ref, including after a failed window. Expired uploads require fresh approval. Choose windows and fps. Bounded reads batch whole pages (16 MiB, estimated context, 60s between-page checks). Follow next_cursor with identical parameters; report partial coverage and pending audio. Stop on denial.',
    async execute(toolCallId, args, signal, _update, ctx) {
      if (!supported(pi, ctx)) throw new Error('Native video requires the ChatGPT Codex Astra route with images enabled.');
      const { path, source_ref, start, end, fps, resolution, cursor, auto_page, modalities = ['frames', 'audio'] } = args;
      if ((path === undefined) === (source_ref === undefined) || (cursor && !source_ref)) {
        throw new Error('Use path for a new video or source_ref for a previous upload. Paging requires source_ref.');
      }
      if (source_ref !== undefined && !/^[0-9a-f-]{36}$/.test(source_ref)) throw new Error('Unknown video reference in this session.');
      if (end !== undefined && (!Number.isFinite(end) || end <= (start ?? 0))) throw new Error('end must be after start.');
      if (auto_page === true && end === undefined) throw new Error('Automatic pagination requires end.');
      if (fps === 'source' && (end === undefined || !modalities.includes('frames'))) {
        throw new Error('Source fps requires a short frame window with end.');
      }
      checkCancellation(signal);
      const refs = sources ??= require('./references.js')(pi);
      const session = sessionKey(ctx), active = pages;
      const sameSession = () => refs === sources && active === pages && session === sessionKey(ctx);
      const signedIn = await identity(pi, ctx);
      if (owner && owner !== signedIn.principal) throw new Error('Codex account changed. Start a new video session.');
      const file = path === undefined ? undefined : await approve(pi, ctx, path, signal);
      checkCancellation(signal);
      const auth = file ? await identity(pi, ctx) : signedIn;
      if (auth.principal !== signedIn.principal) throw new Error('Codex account changed during approval.');
      if (!sameSession()) throw new Error('Video session changed.');
      const { createClient, diagnostic, errorKind, check } = require('./hosted.js');
      const alias = source_ref ?? require('node:crypto').randomUUID();
      let state, saved;
      if (!file) {
        const existing = await refs.lookup(ctx, auth.principal, alias);
        if (!existing) throw new Error('Unknown video reference. Resume the original Pi session, branch and Codex login. No upload attempted.');
        if (existing.unreadable) throw new Error('Unreadable video reference. Check the original Windows user, Pi session and Codex login. No upload attempted.');
        ({ state, saved } = existing);
      }
      if (!sameSession()) throw new Error('Video session changed.');
      owner = auth.principal;
      const verify = async () => {
        checkCancellation(signal);
        check(sameSession(), 'Video session changed. Stop.');
        const current = await identity(pi, ctx).catch(() => undefined);
        check(current && current.principal === auth.principal && current.principal === owner,
          'Video account, model or access changed. Stop; do not retry.');
        const entry = state && await refs.lookup(ctx, current.principal, alias);
        checkCancellation(signal);
        check(sameSession() && (!state || entry?.state === state) && supported(pi, ctx), 'Video session, branch or model changed. Stop.');
        return current;
      };
      const checkpoint = async next => {
        check(sameSession(), 'Video session changed during upload.');
        saved = await refs.remember(ctx, auth.principal, alias, next);
        state = next;
        await verify();
      };
      if (state?.stage !== 'ready') {
        try {
          const { token } = await verify();
          const client = createClient({ token, signal, checkpoint, beforeMetadata: verify, beforeRetry: verify });
          const ref = file ? await client.upload(file.path, file.stat) : await client.resume(state);
          await checkpoint({ stage: 'ready', ref });
        } catch (error) {
          checkCancellation(signal);
          if (!state) throw error;
          const reason = diagnostic(error);
          throw new Error(`${errorKind(error)}: ${reason} ${uploadAdvice(alias, saved, reason)}`);
        }
      }
      const { ref } = state;
      let page = 0;
      const read = async params => {
        if (fps !== 'source' || params.modalities.length) page++;
        const { token } = await verify();
        return createClient({ token, signal, beforeRetry: verify }).view({ source_ref: ref, ...params });
      };
      const { readWindow, allowance } = require('./window.js');
      const request = { start, end, fps, resolution, cursor, auto_page, modalities };
      let result;
      try {
        const budget = allowance(ctx.getContextUsage?.(), pages.slice(prior), pages.slice(0, prior));
        result = await readWindow(read, alias, request, budget, saved);
        await verify();
      } catch (error) {
        checkCancellation(signal);
        throw windowError(alias, saved, start, end, cursor, `${errorKind(error)}: ${diagnostic(error)}`, page);
      }
      checkCancellation(signal);
      if (!sameSession()) throw new Error('Video session changed.');
      const { content, details, tokens, bytes, retire } = result;
      // Retire only earlier turns, never an unseen sibling call.
      pages.splice(0, retire);
      prior -= retire;
      pages.push({ role: 'toolResult', toolCallId, toolName: name, isError: false, session, content, details, tokens, bytes });
      return { content, details: undefined };
    },
  });
};

function checkCancellation(signal) {
  if (signal?.aborted) throw new DOMException('Video request cancelled.', 'AbortError');
}

function uploadAdvice(alias, saved, reason) {
  const scope = saved ? 'saved session' : 'current process only';
  const advice = /\bSOURCE_(?:EXPIRED|NOT_FOUND)\b/.test(reason)
    ? '' : ' Do not reupload.';
  return `Existing upload (${scope}): ${JSON.stringify({ source_ref: alias })}.${advice}`;
}

function windowError(alias, saved, start, end, cursor, reason, page) {
  const from = Number.isFinite(start) ? start : 0;
  const to = Number.isFinite(end) ? end : 'default';
  return new Error(`${reason} Window [${from}, ${to}) seconds${cursor ? ' (continued page)' : ''}. ` +
    `${page ? `Page ${page} in this call` : 'Metadata probe'}. No media delivered. ` +
    uploadAdvice(alias, saved, reason));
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
  if (stat.size > require('./hosted.js').MAX_BYTES) {
    throw new Error('Video exceeds 512 MiB. Split it into smaller MP4 or WebM files before requesting upload.');
  }
  if (!preapproved) {
    const timeout = 300_000;
    const started = performance.now();
    let approved, failed = false;
    try {
      approved = await ctx.ui.confirm('Upload video to OpenAI?', `${path}\nThe entire file will be stored on your ChatGPT account, even for a short window. This session can reuse it after resume.`, { signal, timeout });
    } catch { failed = true; }
    checkCancellation(signal);
    if (approved !== true) {
      if (performance.now() - started >= timeout) throw new Error('Upload confirmation timed out; nothing uploaded. Ask before prompting again.');
      if (failed) throw new Error('Upload confirmation unavailable. Nothing uploaded.');
      throw new Error('Upload declined. Stop; do not retry or use another route.');
    }
  }
  return { path, stat };
}
