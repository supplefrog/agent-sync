'use strict';

// A high-confidence accident guard, not a shell interpreter or sandbox.
const path = require('node:path').win32;
const os = require('node:os');

function normalize(value, cwd, home) {
  const target = value.trim().replace(/^(?:Microsoft\.PowerShell\.Core\\)?FileSystem::/i, '')
    .replace(/\\/g, '/').replace(/^\/\/\?\//, '')
    .replace(/^(?:~|\$(?:home|\{home\}|env:userprofile|\{env:userprofile\})|%userprofile%)(?=\/|$)/i, () => home)
    .replace(/^\/(?:mnt\/)?([a-z])(?:\/|$)/i, '$1:/')
    .replace(/^(?:%systemroot%|\$env:systemroot|\$\{env:systemroot\})(?=\/|$)/i, () => process.env.SystemRoot || 'C:\\Windows');
  // Resolve before stripping globs: neither "*" nor "/*" means an empty path.
  return path.resolve(cwd, target).replace(/[\\]+$/, '').toLowerCase();
}

function protectedTarget(value, cwd, home) {
  const dest = normalize(value, cwd, home).replace(/\\(?:\*+|\*\.\*|\.\*)$/, '');
  if (/^(?:[a-z]:)?(?:\\(?:users|windows|program files(?: \(x86\))?|programdata|home(?:\\[^\\]+)?|root))?$/.test(dest)) return true;
  if (dest === normalize('%SystemRoot%', cwd, home)) return true;
  if (/^\\\\[^\\]+\\[^\\]+$/.test(dest)) return true;
  return ['', 'Documents', 'Documents/Codex', 'Documents/Projects', 'Documents/Projects/agent-sync',
    '.claude', '.codex', '.pi', '.gemini', '.t3'].some(root => dest === normalize(root, home, home));
}

// Keep quoted wrapper bodies intact until we know which command owns them.
function* statements(source) {
  let quote = '', word = '', words = [];
  function flush() {
    if (word) words.push(word);
    word = '';
  }
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (c === '\x60' && quote !== "'" && i + 1 < source.length) {
      word += source[++i];
    } else if (quote === '"' && c === '\\' && /["$]/.test(source[i + 1]) &&
               /^-[a-z]*c$/i.test(words.at(-1)) && words.some(w => /^(?:.*[\\/])?(?:bash|sh|zsh)(?:\.exe)?$/i.test(w))) {
      word += source[++i];
    } else if (quote) {
      if (c === quote) quote = '';
      else word += c;
    } else if (c === '"' || c === "'") {
      quote = c;
    } else if (c === '#' && !word) {
      while (i + 1 < source.length && !/[\r\n]/.test(source[i + 1])) i++;
    } else if (';|&\r\n(){}'.includes(c) && !(c === '{' && word.endsWith('$'))) {
      if (c === '}' && word.includes('$' + '{')) { word += c; continue; }
      flush();
      if (words.length) yield [words, c];
      words = [];
    } else if (/[\s,]/.test(c)) {
      flush();
    } else word += c;
  }
  flush();
  if (words.length) yield [words, ''];
}

function paths(args, dos = false) {
  const targets = [];
  for (let i = 0; i < args.length; i++) {
    const arg = args[i].replace(/^-(?:literalpath|path):/i, '');
    if (/^-(?:filter|include|exclude|credential|stream|erroraction|warningaction|informationaction|progressaction|errorvariable|warningvariable|informationvariable|outvariable|outbuffer|pipelinevariable)$/i.test(arg)) i++;
    else if (!arg.startsWith('-') && !(dos && /^\/(?:[sfqa]|a:[-a-z]+)$/i.test(arg))) targets.push(arg);
  }
  return targets;
}

function check(command, cwd, home, depth = 0) {
  let pipe = false;
  for (const [words, separator] of statements(command)) {
    const fromRoot = pipe;
    pipe = false;
    while (/^(?:\.|then|do|else|elif|\w+=.*)$/i.test(words[0])) words.shift();
    if (!words.length) continue;
    const name = path.basename(words[0]).toLowerCase().replace(/\.(exe|cmd|com|bat)$/, '');
    const args = words.slice(1);
    if (/^(?:cmd|pwsh|powershell|bash|sh|zsh|wsl|sudo|env|command)$/.test(name)) {
      let inner;
      if (/^(pwsh|powershell)$/.test(name)) {
        const pos = args.findIndex(a => /^-(?:e|en|enc|encodedcommand|c|command)$/i.test(a));
        if (pos >= 0) inner = /^-e/i.test(args[pos])
          ? Buffer.from(args[pos + 1] || '', 'base64').toString('utf16le')
          : args.slice(pos + 1).join(' ');
      } else if (/^(cmd|bash|sh|zsh)$/.test(name)) {
        const pos = args.findIndex(a => name === 'cmd' ? /^\/{1,2}[ck]$/i.test(a) : /^-[a-z]*c$/i.test(a));
        if (pos >= 0) inner = args.slice(pos + 1).join(' ');
      } else {
        let pos = 0;
        while (pos < args.length && (/^-/.test(args[pos]) || /^\w+=/.test(args[pos]))) {
          pos += /^(?:-d|--distribution|-u|--user|--cd)$/.test(args[pos]) ? 2 : 1;
        }
        inner = args.slice(pos).join(' ');
      }
      if (inner) {
        if (depth >= 12) return 'Too many nested shell wrappers to check.';
        const reason = check(inner, cwd, home, depth + 1);
        if (reason) return reason;
      }
      continue;
    }

    if (/^(cd|chdir|set-location|sl|pushd|push-location)$/.test(name)) {
      const dir = paths(args.filter(a => !/^\/d$/i.test(a)))[0];
      if (dir) cwd = normalize(dir, cwd, home) + '\\';
      continue;
    }
    if (/^(get-childitem|gci|dir|ls|get-item|gi)$/.test(name)) {
      const targets = paths(args);
      const filter = args.findIndex(a => /^-filter$/i.test(a));
      // A broad wildcard or an unresolved variable can still select everything.
      const narrowed = filter >= 0 && /^[*?.]*\w[\w.*?-]*$/.test(args[filter + 1] || '');
      pipe = !narrowed && separator === '|' && (targets.length ? targets : ['.']).some(t => protectedTarget(t, cwd, home));
      continue;
    }
    if (args.length && args.every(a => /^(?:\/\?|-\?|--help)$/.test(a))) continue;
    const whatIf = args.some((a, i) => /^-whatif(?::\$?true)?$/i.test(a) && !args.slice(0, i).includes('--'));
    if (/^(remove-item|rm|ri|del|erase|rd|rmdir)$/.test(name)) {
      if (whatIf) continue;
      if (fromRoot || paths(args, /^(del|erase|rd|rmdir)$/.test(name)).some(t => protectedTarget(t, cwd, home)))
        return 'Blocked deletion of a protected root or its contents. Target a specific child instead.';
    }
    if ((!whatIf && /^(clear-disk|format-volume|remove-partition|initialize-disk|new-partition|resize-partition)$/.test(name)) ||
        (name === 'format' && args.some(a => /^(?:[a-z]:|\\\\)/i.test(a))) ||
        /^(diskpart|mkfs(?:\..+)?|wipefs|blkdiscard)$/.test(name) ||
        (name === 'diskutil' && /^(erasedisk|erasevolume|partitiondisk)$/i.test(args[0])) ||
        (name === 'dd' && args.some(a => /^of=\/dev\//.test(a))) ||
        (name === 'shred' && args.some(a => /^\/dev\//.test(a))) ||
        (/^(fdisk|parted|sfdisk)$/.test(name) && args.some(a => /^\/dev\//.test(a)) &&
         !args.some(a => /^(?:-l|--list|print)$/.test(a)))) return 'Blocked destructive disk operation: ' + name;
  }
}

function reason(command, cwd = process.cwd(), home = os.homedir()) {
  if (typeof command === 'string') return check(command, normalize(cwd, home, home) + '\\', home);
}

function decision(input) {
  const ag = input.toolCall;
  const args = ag ? ag.args : input.tool_input;
  const command = ag ? args?.CommandLine : typeof args === 'string' ? args : args?.command;
  const why = reason(command, args?.Cwd || input.cwd || undefined);
  if (ag) return why ? { decision: 'deny', reason: why } : { decision: 'allow' };
  if (!why) return;
  return {
    hookSpecificOutput: {
      hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: why,
    },
  };
}

module.exports = { reason, decision };
if (require.main === module) {
  try {
    const value = decision(JSON.parse(require('node:fs').readFileSync(0, 'utf8').replace(/^\uFEFF/, '')));
    if (value) console.log(JSON.stringify(value));
  } catch {
    // Malformed input or a runtime fault must not disable all shell tools.
  }
}
