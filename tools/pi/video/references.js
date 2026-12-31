'use strict';

const { execFile } = require('node:child_process');
const { createHash, randomUUID } = require('node:crypto');
const fs = require('node:fs/promises');
const { join, relative } = require('node:path');

const legacy = 'agent-sync.video_view.v1';
const tag = 'agent-sync.video_view.v2';
const base64 = s => typeof s === 'string' && s.length <= 32768 && /^[a-zA-Z0-9+/]+={0,2}$/.test(s);

const digest = values => createHash('sha256').update(JSON.stringify(values)).digest('base64');

// Fixed command and executable. Only the reference and binding digest cross stdin,
// never the OAuth token, media, or a private value on the process command line.
function dpapi(seal, data, entropy) {
  const dir = join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0');
  const script = `
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Security
    $bytes = [Convert]::FromBase64String([Console]::ReadLine())
    $scope = [Convert]::FromBase64String([Console]::ReadLine())
    $result = [Security.Cryptography.ProtectedData]::${seal ? 'Protect' : 'Unprotect'}($bytes,$scope,'CurrentUser')
    [Console]::Write([Convert]::ToBase64String($result))`;
  return new Promise((resolve, reject) => {
    const proc = execFile(join(dir, 'powershell.exe'), ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
      { cwd: dir, windowsHide: true, timeout: 10000, maxBuffer: 32768 }, (error, out) => {
        if (error || !base64(out)) reject(new Error('Video reference protection unavailable.'));
        else resolve(out);
      });
    proc.stdin.on('error', reject);
    proc.stdin.end(`${data}\n${entropy}\n`);
  });
}

function validState(state) {
  if (!state || Object.keys(state).length !== 2) return false;
  if (state.stage === 'uploaded') return typeof state.fileId === 'string' && /^[a-zA-Z0-9_-]+$/.test(state.fileId);
  return state.stage === 'ready' && typeof state.ref === 'string' && state.ref.trim() && !/https?:|[?&]sig=/i.test(state.ref);
}

// This is an expendable index, not a session store. Concurrent snapshots can
// lose a hit, never expose a partial write or authenticate a different binding.
const cacheTag = 'agent-sync.video_view.upload.v1';
const maxEntries = 64;

async function readIndex(file) {
  let handle;
  try {
    const stat = await fs.lstat(file);
    if (!stat.isFile() || stat.size > maxEntries * 33000) return new Map();
    handle = await fs.open(file, 'r');
    const bytes = Buffer.alloc(stat.size);
    const { bytesRead } = await handle.read(bytes);
    if (bytesRead !== stat.size) return new Map();
    const entries = Object.entries(JSON.parse(bytes.toString('utf8')));
    if (entries.length <= maxEntries && entries.every(([key, value]) =>
      key.length === 44 && base64(key) && base64(value))) return new Map(entries);
  } catch { /* Missing, unreadable or corrupt. */ }
  finally { await handle?.close(); }
  return new Map();
}

function uploadCache(principal, sha256, protect) {
  const root = process.env.LOCALAPPDATA;
  if (process.platform !== 'win32' || !/^[a-z]:[\\/][^:]+$/i.test(root)) return;
  const dir = join(root, 'agent-sync');
  const file = join(dir, 'pi-video-uploads.json');
  const key = digest([principal, sha256]);
  const entropy = digest([cacheTag, principal, sha256]);
  let hit;

  async function update(sealed) {
    await fs.mkdir(dir, { recursive: true });
    if (relative(dir, await fs.realpath(dir))) return;
    const entries = await readIndex(file);
    if (!sealed && entries.get(key) !== hit) return;
    entries.delete(key);
    if (sealed) entries.set(key, sealed);
    if (entries.size > maxEntries) entries.delete(entries.keys().next().value);
    const temp = file + '.' + randomUUID() + '.tmp';
    const handle = await fs.open(temp, 'wx', 0o600);
    try {
      try { await handle.writeFile(JSON.stringify(Object.fromEntries(entries))); }
      finally { await handle.close(); }
      await fs.rename(temp, file);
    } finally { await fs.unlink(temp).catch(() => {}); }
  }

  return {
    async lookup() {
      try {
        if (relative(dir, await fs.realpath(dir))) return;
        const sealed = (await readIndex(file)).get(key);
        if (!sealed) return;
        const raw = await protect(false, sealed, entropy);
        const state = JSON.parse(Buffer.from(raw, 'base64').toString('utf8'));
        if (state.stage !== 'ready' || !validState(state)) return;
        hit = sealed;
        return state;
      } catch { /* Never trust a reference that cannot be opened. */ }
    },
    async remember(state) {
      if (state.stage !== 'ready' || !validState(state)) return;
      try {
        const sealed = await protect(true, Buffer.from(JSON.stringify(state)).toString('base64'), entropy);
        if (base64(sealed)) await update(sealed);
      } catch { /* No plaintext fallback. */ }
    },
    async evict() {
      if (hit) await update().catch(() => {});
    },
  };
}

// Authenticate the append-only checkpoint chain. Pi custom entries stay outside
// model context. A copied, relabelled or reordered checkpoint must not open.
function receipt(ctx, principal, alias) {
  const file = ctx.sessionManager?.getSessionFile();
  const id = ctx.sessionManager?.getSessionId();
  const scope = [file, id, principal, alias];
  let stamp = digest([tag, ...scope]);
  if (process.platform !== 'win32' || !file || !id) return { stamp };
  const entries = ctx.sessionManager.getBranch().filter(e => e.type === 'custom' &&
    (e.customType === tag || e.customType === legacy) && e.data?.alias === alias);
  const old = entries[0]?.customType === legacy;
  if (entries.length > (old ? 1 : 2)) return;
  const seen = new Set();
  let sealed, entropy;
  for (const entry of entries) {
    sealed = entry.data.sealed;
    if (entry.customType !== entries[0].customType || !base64(sealed) || seen.has(sealed)) return;
    seen.add(sealed);
    entropy = old ? digest([legacy, ...scope]) : stamp;
    stamp = digest([entropy, sealed]);
  }
  return { stamp, sealed, entropy, old, persistent: true };
}

module.exports = function references(pi, protect = dpapi) {
  const cache = new Map();
  return {
    uploadCache: (principal, sha256) => uploadCache(principal, sha256, protect),
    async remember(ctx, principal, alias, state) {
      if (!validState(state)) throw new Error('Invalid video reference.');
      const current = receipt(ctx, principal, alias);
      const cached = cache.get(alias);
      if (!current || (cached ? current.stamp !== cached.stamp : current.sealed)) throw new Error('Video branch changed.');
      let saved = false, stamp = current.stamp;
      if (current.persistent) {
        let sealed;
        try {
          sealed = await protect(true, Buffer.from(JSON.stringify(state)).toString('base64'), stamp);
        } catch { /* The live session can still use the upload. */ }
        if (receipt(ctx, principal, alias)?.stamp !== stamp) throw new Error('Video session or branch changed.');
        if (base64(sealed)) {
          try {
            pi.appendEntry(tag, { alias, sealed });
            stamp = digest([stamp, sealed]);
            saved = true;
          } catch { /* Never downgrade to plaintext persistence. */ }
        }
      }
      cache.set(alias, { state, stamp, saved });
      return saved;
    },
    async lookup(ctx, principal, alias) {
      const current = receipt(ctx, principal, alias);
      if (!current) return;
      const cached = cache.get(alias);
      if (cached) return cached.stamp === current.stamp ? cached : undefined;
      const { sealed, old, entropy, stamp } = current;
      if (!sealed) return;
      let value;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          value = await protect(false, sealed, entropy);
          break;
        } catch { /* A transient PowerShell or DPAPI failure can clear on a second attempt. */ }
      }
      if (receipt(ctx, principal, alias)?.stamp !== stamp) return;
      if (!value) return { unreadable: true };
      try {
        const raw = Buffer.from(value, 'base64').toString('utf8');
        const state = old ? { stage: 'ready', ref: raw } : JSON.parse(raw);
        if (!validState(state)) return { unreadable: true };
        const entry = { state, stamp, saved: true };
        cache.set(alias, entry);
        return entry;
      } catch { return { unreadable: true }; }
    },
  };
};
