# Codex Model Overrides

Guardrails for OpenAI Codex models (`codex` / `GPT-6.3 Astra`):

- **Verification & rigor:** Verify every claim, fix, and build with actual command or test output before reporting completion; cite only observed paths, symbols, and outputs, and optimize for total system cost over local patches.
- **Visual verification:** Never assume UI/UX or HTML output looks right from code alone—preview rendered output in the browser when building interfaces.
- **Public repo privacy:** Scrub all private local paths, usernames, account data, tokens, and unrelated thread notes before posting comments, issues, or PRs on public GitHub repositories.
- **Codex-app Chrome note:** Follow `AGENTS.md` (`preview_*` or `chrome-devtools` CLI) by default; only inside the Codex desktop app where the bundled OpenAI Chrome plugin is live may `node_repl.js` (`setupBrowserRuntime()`) be used for ordinary browsing to skip Chrome's remote-debugging prompt. Avoid `/json/*` HTTP CDP endpoints (404 on Chrome 136+).
