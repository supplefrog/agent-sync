'use strict';

const { execFile } = require('node:child_process');
const { createHash } = require('node:crypto');
const { join } = require('node:path');

const tag = 'agent-sync.video_view.v1';
const base64 = s => typeof s === 'string' && s.length <= 32768 && /^[a-zA-Z0-9+/]+={0,2}$/.test(s);

// Pi custom entries survive a resume but are not sent to the model. Bind DPAPI to the
// exact session, principal and public alias so a copied or relabelled entry won't open.
function binding(ctx, principal, alias) {
  if (process.platform !== 'win32') return;
  const file = ctx.sessionManager?.getSessionFile();
  const id = ctx.sessionManager?.getSessionId();
  if (file && id) return createHash('sha256').update(JSON.stringify([tag, file, id, principal, alias])).digest('base64');
}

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

function receipt(ctx, alias) {
  const matches = ctx.sessionManager.getBranch().filter(e => e.type === 'custom' && e.customType === tag && e.data?.alias === alias);
  return matches.length === 1 ? matches[0].data.sealed : undefined;
}

module.exports = function references(pi) {
  const cache = new Map();
  return {
    async remember(ctx, principal, alias, ref) {
      const scope = binding(ctx, principal, alias);
      let sealed;
      if (scope) {
        try {
          const value = await dpapi(true, Buffer.from(ref).toString('base64'), scope);
          if (scope === binding(ctx, principal, alias)) {
            pi.appendEntry(tag, { alias, sealed: value });
            sealed = value;
          }
        } catch {
          // Never downgrade to plaintext persistence. The live session can still use the upload.
        }
        if (scope !== binding(ctx, principal, alias)) throw new Error('Video session changed.');
      }
      cache.set(alias, { ref, principal, scope, sealed });
      return !!sealed;
    },
    async lookup(ctx, principal, alias) {
      const scope = binding(ctx, principal, alias);
      const cached = cache.get(alias);
      if (cached && (cached.scope !== scope || cached.principal !== principal)) return;
      if (cached && !cached.sealed) return cached;
      if (!scope) return;
      const sealed = receipt(ctx, alias);
      if (!base64(sealed)) return;
      if (cached) return cached.sealed === sealed ? cached : undefined;
      try {
        const ref = Buffer.from(await dpapi(false, sealed, scope), 'base64').toString('utf8');
        if (!ref || scope !== binding(ctx, principal, alias) || sealed !== receipt(ctx, alias)) return;
        const entry = { ref, principal, scope, sealed };
        cache.set(alias, entry);
        return entry;
      } catch { return; }
    },
  };
};
