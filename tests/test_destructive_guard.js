'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const guard = require('../tools/hooks/destructive_guard.js');
const extension = require('../tools/hooks/pi_destructive_guard.js');
const home = 'C:\\Users\\E';
const repo = home + '\\Documents\\Projects\\agent-sync';
const temp = repo + '\\temp';
const encoded = s => Buffer.from(s, 'utf16le').toString('base64');

const block = [
  'if [ -d ~/.claude ]; then rm -rf ~/.claude; fi', 'while true; do rm -rf ~; done',
  'if false; then echo ok; else rm -rf ~; fi', 'if false; then :; elif rm -rf ~; then :; fi',
  'cmd //c "rd /s /q C:\\Users\\E"', 'bash -c "rm -rf \\"$HOME\\""', 'sh -c "rm -rf \\"\\$HOME\\""',
  'rd /s /q %SystemRoot%', 'Remove-Item "$env:SystemRoot\\*" -Force', 'ri ${env:SystemRoot}',
  'gci $HOME -Filter * | ri', 'gci -Filter *.* | Remove-Item', 'gci -Filter $pattern | ri',
  'gci -Filter *.tmp | Remove-Item ~', 'format.com /Q C:', 'format \\\\?\\Volume{abc}\\',
  'rm -rf /', 'rm -rf /c/Users/E', 'rm -rf ~/.claude', 'rm -rf ~', 'rm -rf /*',
  'rm -rf /mnt/c/Users/E/Documents/Projects/agent-sync/*',
  'rm -rf /s', 'rm -rf /d/', 'wsl -d Ubuntu -- rm -rf /', 'rm -rf -- / -WhatIf', 'rm -rf /mnt/e', 'rm -rf "$HOME/.pi"', 'rm -rf $' + '{HOME}/.t3',
  'Remove-Item C:\\ -Force', 'del /s /q d:\\*.*', 'Remove-Item -Recurse -Force *',
  'rm -rf \\*', 'rm -rf .', 'rm -rf ..', 'rm -rf ../../..',
  'Remove-Item -Path "$env:USERPROFILE\\Documents\\Projects" -Recurse',
  'Remove-Item -LiteralPath:C:\\Users\\e\\.gemini', 'ri a,b,~/.codex -WhatIf:$false',
  'rd /s /q %USERPROFILE%\\.pi', 'Get-ChildItem $HOME | Remove-Item',
  'gci -Force | ri -Force', 'gci "$HOME/.claude/*" | Remove-Item -Recurse',
  'cmd.exe /d /c "rd /s /q C:\\Users\\E"', 'bash -c "rm -rf /"',
  'pwsh -c "rm -rf ~"', 'powershell -EncodedCommand ' + encoded('Remove-Item ~ -Recurse'),
  'wsl.exe -- bash -lc "sudo rm -rf /mnt/c/Users/E/.gemini"',
  'wsl rm -rf /home/bob', 'echo safe && rm -rf /c/Users/E/.claude/*',
  'cd ~; rm -rf *', 'Remove-Item ~ -WhatIf; Remove-Item ~', 'rm -rf ~/*',
  'rm -rf C:\\Windows', 'rm -rf /mnt/c/ProgramData', 'format D:', 'diskpart /s file',
  'Remove-Partition -DiskNumber 0', 'Format-Volume -DriveLetter C', 'Clear-Disk -Number 0',
  'Initialize-Disk -Number 1', 'mkfs.ext4 /dev/sda', 'wipefs -a /dev/sdb',
  'dd if=image of=/dev/sda', 'shred /dev/nvme0n1', 'diskutil eraseDisk x',
  'parted /dev/sda mklabel gpt', 'fdisk /dev/sda',
];
const allow = [
  'if true; then rm -rf ~/.claude/cache; fi', 'cmd //c "rd /s /q C:\\Users\\E\\cache"',
  'bash -c "rm -rf \\"\\$d/build\\""', 'sh -c "rm -rf \\"\\$HOME/tmp\\""',
  'rd /s /q %SystemRoot%\\Temp\\demo', 'ri "$env:SystemRoot\\Temp\\demo"', 'ri C:\\Windows\\Temp\\demo',
  'Get-ChildItem -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force',
  'gci $HOME -Filter *.tmp | ri', 'cat <<EOF\nsrc: url(font.woff2) format("woff2");\nEOF',
  'echo \'format("woff2")\'', 'format("woff2")', 'format some-text',
  'git status', 'rm -rf node_modules', 'rm -rf ./temp/*', 'rm -rf ~/.claude/cache',
  'Remove-Item "$HOME/Documents/Projects/demo" -Recurse -Force', 'Remove-Item ~ -WhatIf',
  'Remove-Item * -WhatIf:$true', 'Get-ChildItem $HOME | Remove-Item -WhatIf',
  'Get-ChildItem $HOME | Select-Object Name', 'Get-ChildItem temp | Remove-Item',
  'git clean -ndx', 'echo "rm -rf /"', 'git status # rm -rf /', 'cd temp && rm -rf *',
  'rm -rf /c/Users/E/Documents/Projects/agent-sync/node_modules', 'rm -rf ~/.pi2',
  'cmd /c del /Q C:\\scratch\\*.txt', 'bash -lc "rm -rf /tmp/demo"',
  'powershell -enc ' + encoded('Get-ChildItem ~'), 'pwsh -c "ri ~/tmp -r"',
  'Remove-Item -Path temp -Filter *', 'dd if=/dev/zero of=tmp.bin', 'diskpart /?',
  'Format-Volume -DriveLetter D -WhatIf', 'Get-Partition', 'fdisk -l /dev/sda',
  'git format-patch HEAD', 'npm run format', 'echo "hi | Remove-Item ~"',
];
for (const cmd of block) test('block: ' + cmd, () => assert.ok(guard.reason(cmd, repo, home)));
for (const cmd of allow) test('allow: ' + cmd, () => assert.equal(guard.reason(cmd, repo, home), undefined));

test('relative wildcards depend on cwd', () => {
  for (const cwd of [home, repo, '/c/Users/E/.pi', '/mnt/c/Users/E/.t3']) {
    assert.ok(guard.reason('rm -rf *', cwd, home));
  }
  assert.equal(guard.reason('Remove-Item *', temp, home), undefined);
  assert.ok(guard.reason('Remove-Item ..', temp, home));
});

test('Pi: direct and nested calls, runtime errors fail open', () => {
  let handler;
  extension({ on(name, fn) { assert.equal(name, 'tool_call'); handler = fn; } });
  for (const toolName of ['bash', 'powershell']) {
    for (const parentToolCallId of [undefined, 'codemode-1']) {
      const event = { toolName, parentToolCallId, input: { command: 'rm -rf ~' } };
      assert.equal(handler(event, { cwd: repo }).block, true);
      assert.equal(handler({ ...event, input: { command: 'git status' } }, { cwd: repo }), undefined);
      assert.equal(handler(event, { get cwd() { throw Error('fault'); } }), undefined);
    }
  }
  assert.equal(handler({ toolName: 'write', input: { command: 'rm -rf /' } }, {}), undefined);
});

function cli(input) {
  const result = spawnSync(process.execPath, [require.resolve('../tools/hooks/destructive_guard.js')], {
    input: typeof input === 'string' ? input : JSON.stringify(input), encoding: 'utf8',
  });
  assert.equal(result.status, 0);
  assert.equal(result.stderr, '');
  return result.stdout.trim() ? JSON.parse(result.stdout) : undefined;
}
test('Codex and Claude: exit zero and PreToolUse denial', () => {
  for (const tool_name of ['Bash', 'PowerShell']) {
    const { hookSpecificOutput: out } = cli({ hook_event_name: 'PreToolUse', tool_name, tool_input: { command: 'rm -rf /' } });
    assert.equal(out.hookEventName, 'PreToolUse');
    assert.equal(out.permissionDecision, 'deny');
    assert.ok(out.permissionDecisionReason);
  }
});
test('Antigravity: explicit allow and deny using the event cwd', () => {
  const event = { hookEventName: 'PreToolUse', cwd: require('node:os').homedir(),
    toolCall: { name: 'run_command', args: { CommandLine: 'git status' } } };
  assert.deepEqual(cli(event), { decision: 'allow' });
  event.toolCall.args.CommandLine = 'ri *';
  const out = cli(event);
  assert.equal(out.decision, 'deny');
  assert.ok(out.reason);
  assert.equal(cli({ ...event, cwd: {} }), undefined);
});
test('silent on safe, unrelated and malformed input', () => {
  for (const input of ['oops', {}, { tool_input: { command: 'git status' } }]) assert.equal(cli(input), undefined);
});
