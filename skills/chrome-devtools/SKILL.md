---
name: chrome-devtools
description: Drive the user's already-open local Chrome (signed-in tabs, extensions, chrome:// pages, DevTools network/console/CSS/performance) directly from any agent via the zero-overhead chrome-devtools CLI—never delegate local Chrome to Codex. Prefer T3 Preview (preview_*) for ordinary web browsing and dev servers when signed-in local Chrome isn't needed.
---

# Chrome DevTools CLI (Local Chrome)

Use the local `chrome-devtools` CLI (`C:\Users\E\.local\bin\chrome-devtools.cmd`) to interact directly with the user's already-open Chrome—from any model/harness without MCP schema overhead or Codex delegation.

## When to Use vs. T3 Preview
- **Default to T3 Preview (`preview_*`)** for ordinary web work, public pages, and local dev servers.
- **Use `chrome-devtools`** when you need the user's already-open local Chrome: signed-in sessions/tabs, `chrome://` pages, browser extensions, or deep DevTools inspection (network, console, CSS, performance, heap).

## Connecting (Single Persistent Daemon)
Prerequisite: remote debugging enabled in Chrome (`chrome://inspect/#remote-debugging`).

1. Check if the daemon is already running with `--autoConnect`:
   ```powershell
   chrome-devtools status
   ```
2. If not running—or if `args=` does **not** include `--autoConnect`—start it explicitly first:
   ```powershell
   chrome-devtools start --autoConnect --categoryExtensions --no-usage-statistics
   ```
   > **Important:** Do **not** run `chrome-devtools list_pages` while the daemon is stopped; implicit startup omits `--autoConnect` and launches a separate isolated headless Chrome instead of attaching to the user's open Chrome.
3. Keep the daemon running across commands, turns, and future sessions so Chrome's remote-debugging approval prompt fires at most once per browser session. On Windows, `chrome-devtools.ps1` launches `start` via a user-level Scheduled Task (`ChromeDevToolsMcpDaemon`) so the daemon lives outside agent shell Job Objects and survives shell exit. Never call `chrome-devtools stop` at the end of a task—only stop it if explicitly requested or when changing startup flags.

## Command Rules
- Required parameters are **positional** (no flag name); optional parameters are `--flag value`.
- Pass `--output-format=json` when structured output helps; run `chrome-devtools <command> --help` for exact args.
- Prefer `take_snapshot <pageId>` over `take_screenshot` for page structure and `<uid>` discovery.

## Common Commands

### Tabs & Navigation
```powershell
chrome-devtools list_pages
chrome-devtools new_page "https://example.com" --background true
chrome-devtools select_page 1
chrome-devtools navigate_page 1 --url "https://example.com"
chrome-devtools navigate_page 1 --type reload --ignoreCache true
chrome-devtools close_page 1
```

### Inspect & Interact (`<uid>` from `take_snapshot`)
```powershell
chrome-devtools take_snapshot 1
chrome-devtools click 1 "1_4" --includeSnapshot true
chrome-devtools fill 1 "1_8" "hello" --includeSnapshot true
chrome-devtools type_text 1 "hello" --submitKey "Enter"
chrome-devtools press_key 1 "Control+A"
chrome-devtools hover 1 "1_4"
chrome-devtools handle_dialog 1 accept
chrome-devtools upload_file 1 "1_9" "C:\path\to\file.png"
chrome-devtools take_screenshot 1 --filePath "page.png"
```

### Debugging, Console, Network & Extensions
```powershell
chrome-devtools evaluate_script "() => document.title" --pageId 1
chrome-devtools list_console_messages 1 --types error
chrome-devtools list_network_requests 1 --resourceTypes fetch
chrome-devtools get_network_request 1 --reqid 1
chrome-devtools get_css_styles 1 "1_4"
chrome-devtools list_extensions
chrome-devtools reload_extension "<extension-id>"
```
