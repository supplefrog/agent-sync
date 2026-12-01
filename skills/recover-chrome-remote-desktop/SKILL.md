---
name: recover-chrome-remote-desktop
description: Diagnose and restore an authorized Windows Chrome Remote Desktop host that disappeared, shows offline, or is stuck on Starting host. Use when Codex needs to inspect the local chromoting service, start it from an elevated shell when required, finish legitimate CRD host setup, and verify that the device is visible online.
---

# Recover Chrome Remote Desktop

Recover the installed CRD host through the Windows service first, then verify the signed-in web state. Treat service health and device visibility as separate checks.

## Recovery workflow

1. Confirm the shell is elevated before changing service state:

   ```powershell
   $principal = [Security.Principal.WindowsPrincipal]::new(
     [Security.Principal.WindowsIdentity]::GetCurrent()
   )
   $isAdmin = $principal.IsInRole(
     [Security.Principal.WindowsBuiltInRole]::Administrator
   )
   [pscustomobject]@{
     User = [Security.Principal.WindowsIdentity]::GetCurrent().Name
     IsAdmin = $isAdmin
   }
   ```

   Stop if `IsAdmin` is false. Ask the user to reopen Codex with **Run as administrator**. Never attempt a UAC bypass or automate a UAC consent prompt.

2. Inspect the installed host without printing the contents of `host.json`, which can contain sensitive host credentials:

   ```powershell
   Get-Service -Name chromoting -ErrorAction SilentlyContinue |
     Select-Object Name,DisplayName,Status,StartType
   sc.exe qc chromoting
   sc.exe queryex chromoting
   Test-Path 'C:\ProgramData\Google\Chrome Remote Desktop\host.json'
   ```

   On this machine, `chromoting` is the expected `Chrome Remote Desktop Service`. Re-read the current binary path from `sc.exe qc`; do not hard-code a versioned program directory.

3. If the service exists and the shell is elevated, start it:

   ```powershell
   Start-Service -Name chromoting
   Get-Service -Name chromoting |
     Select-Object Name,Status,StartType
   Get-Process -Name remoting_host -ErrorAction SilentlyContinue |
     Select-Object Id,ProcessName,Path
   ```

   Preserve the existing startup type unless evidence shows it is wrong. If the service is disabled, report that state and obtain confirmation before changing it. If it was already configured as `Automatic` on this machine, leave that setting intact.

4. If startup fails or the service immediately stops, collect evidence before repairing anything:

   ```powershell
   sc.exe queryex chromoting
   Get-WinEvent -FilterHashtable @{
     LogName='System'
     ProviderName='Service Control Manager'
     StartTime=(Get-Date).AddMinutes(-15)
   } -ErrorAction SilentlyContinue |
     Where-Object { $_.Message -match 'chromoting|Chrome Remote Desktop' } |
     Select-Object -First 20 TimeCreated,Id,LevelDisplayName,Message
   ```

   Check that the binary reported by `sc.exe qc` and the host-config file exist. Do not delete, replace, or display the config. Do not reinstall CRD unless the service or binary is missing or event evidence identifies a broken installation; obtain confirmation before reinstalling because it may require enrolling the host again.

5. Open `https://remotedesktop.google.com/access/` in the user's existing signed-in local Chrome profile (via Codex's `node_repl` browser-use plugin). Verify all of the following:

   - The expected Google account is active.
   - The local device appears under remote access.
   - The device is shown online and can be selected.

   A running service alone is not completion.

6. If the page still shows `Set up remote access` or `Starting host`, refresh once after confirming the service is running. Complete the normal `Turn on`, device-name, and PIN flow only if enrollment is genuinely absent. Never persist, log, or echo the PIN. Use a PIN supplied by the user only for the current authorized setup action.

7. Report the final service state, whether the device is visible online, and any remaining account or enrollment blocker. Keep the CRD tab open when handing control back to the user.

## Alternate path boundary

If CRD remains unavailable, inspect already installed remote-access paths such as Tailscale or OpenSSH only when the user requests or approves that fallback investigation. Do not enable a new listener, change firewall exposure, or alter remote-access credentials without explicit user authorization. Never bypass Windows elevation or consent controls.

## Validation cases

- Trigger: `My PC disappeared from Chrome Remote Desktop. Codex is running as administrator; restore it and verify it is online.`
- Near miss: `Diagnose why Microsoft Remote Desktop cannot connect to my office server.` This is not a Chrome Remote Desktop host-recovery task.
