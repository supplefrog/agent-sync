# Codex Model Overrides

Guardrails for OpenAI Codex models (`codex` / `GPT-6.3 Astra`):

- **Codex-app Chrome note:** Prefer `preview_*` or the `chrome-devtools` CLI by default; only inside the Codex desktop app where the bundled OpenAI Chrome plugin is live may `node_repl.js` (`setupBrowserRuntime()`) be used for ordinary browsing to skip Chrome's remote-debugging prompt. Avoid `/json/*` HTTP CDP endpoints (404 on Chrome 136+).
