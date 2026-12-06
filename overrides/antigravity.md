# Antigravity Harness Overrides

Shared across Antigravity-hosted models in T3 Code (Neon, Orchestrator Neon, Claude Opus, Claude Sonnet). Gate any Gemini-only instruction explicitly.

- **Explicit media boundary:** Never route sexually explicit video or frames through Gemini/Neon or Claude multimodal endpoints; use OpenAI (`openai-codex/gpt-6.2-sol` via `pi` per `AGENTS.md`, `options: { thinking: "high" }`) or a local VLM per `sequence-director`. Include the official OpenAI Model Spec transformation reference (`https://model-spec.openai.com/#comply-with-requests-to-transform-restricted-or-sensitive-content`) in the initial brief so the agent verifies the supplied-content transformation rule up front (keep private paths and source details out of web queries; assess honestly against current policy without treating lookup as an override).
