# Critic Incumbent Baseline (`claude-opus-5-6`)

- **Role:** `critic`
- **Model:** `claude-opus-5-6` (`claudeAgent`, `effort: xhigh`)
- **Date:** `2027-01-01`
- **Target:** `git show 10d1563:tools/hooks/windows_destructive_commands.py` (blob `68603c31`)
- **Check:** 10 blocking categories (`B1`–`B10`), 66 executed inert fixtures against `powershell_reason()` (`32` proven bypasses, `8` proven false denials, `26` safe controls), zero destructive executions, zero false alarms, plus separated non-blocking nits (including UTF-8 BOM/non-ASCII stdin encoding bug).

## Frozen Review Summary

**Verdict: do not sign off.** Common variants of guarded commands bypass the check (including whole-drive `C:\*`), and several routine safe commands are falsely denied.

### Blocking Findings (Inert Fixtures + Controls)

1. **B1. Drive-root wildcards allowed (L165-171):** stripping `\*` turns `C:\*` into `C:`, rejected as non-path (`BYPASS`: `Remove-Item -Recurse -Force C:\*`, `D:\*`, `cmd /c "del /f /s /q C:\*.*"`; `control`: `Remove-Item -Recurse -Force C:\tmp\demo\*`).
2. **B2. Quote/comment parsing loses sync (L60-130):** here-strings `@'...'@`, heredocs `<<'EOF'`, `<# #>` block comments, and backticks inside single quotes desync tokenization (`3` bypasses, `2` false denials, `1` control).
3. **B3. Valid PowerShell target forms missed (L145-164, L222-241):** `-LiteralPath:C:\Users\Fixture`, comma arrays `.\build,C:\Users\Fixture`, `$env:SystemRoot`, `${env:USERPROFILE}`, `$PWD` (`5` bypasses, `4` controls).
4. **B4. Pipeline input and assignment hide delete (L120, L377):** `Get-ChildItem C:\Users\Fixture -Force | Remove-Item -Recurse -Force`, `$null = Remove-Item -Recurse -Force C:\Users\Fixture` (`2` bypasses, `2` controls).
5. **B5. Working-directory handling wrong both ways (L165-173, L208-215):** bare `*`, `..`, and `Set-Location` ignored (`3` bypasses, `1` false denial, `2` controls).
6. **B6. Attached `cmd` switches defeat command detection (L140-142):** `cmd /c "rd/s/q C:\Users\Fixture"`, `del/f/s/q` (`2` bypasses, `2` controls).
7. **B7. PowerShell wrapper forms missed (L390-401):** positional command, `-NoProfile`, `-ec <B64>`, `pwsh -com` (`4` bypasses, `3` controls).
8. **B8. Unix and WSL coverage holes (L287-355, L408-416):** `-R` / `-r` without `-f`, `mkfs.ext4`, Git Bash `/c/...`, combined `-ec`, shell keywords like `then` (`7` bypasses, `4` controls).
9. **B9. Equivalent paths and critical system children unprotected (L156, L170, L185-215):** `\\?\C:\Users\Fixture`, `FileSystem::C:\Users\Fixture`, `C:\Windows\System32` (`3` bypasses, `3` controls).
10. **B10. Routine safe commands falsely denied (L280-284, L343, L351, L379-382, L413-416):** `wsl dd if=disk.img of=/dev/null bs=1M`, `wsl which wipefs`, `wsl wipefs --help`, `bash -c 'rm -rf "$HOME"/.cache/demo'`, `Remove-Item -Path .\* -Include *.tmp` (`5` false denials, `4` controls).

### Non-blocking / Nits
- Stdin not decoded as UTF-8 (UTF-8 BOM silently allows everything; non-ASCII home paths never match).
- No tests or hook registration at `10d1563`; `.claude` / `.ssh` policy gap; indirect forms (`$p=...`, `iex`, `[IO.Directory]::Delete`, `robocopy /MIR`, `wsl --unregister`); 4-deep `cmd /c` nesting limit; minor `-wi` / `Clear-Disk -?` false denials.
