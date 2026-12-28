---
name: invert
description: Trigger when the user says 'invert' or 'step-function audit', two rounds stall, or a probed direct route beats an existing layer. Design blind from the outcome, then test the incumbent against it.
---

# Invert

Once you inspect an incumbent, its shape looks like a requirement. Even a fresh agent inherits that bias if its brief names the current design. Strip constraints first, design blind second, and let a discriminating probe decide.

## Protocol
1. **Clean Packet:** Read the full user request, user-facing contract/README (not just a summary or title), and live runtime tool schemas or versions (never incumbent internals or notes). Write the outcome, every declared deliverable, one real input with its acceptance check, and the runtime's actual tools and limits. Split constraints into **sourced invariants** (user, external contract, safety, OS, or physics) vs **suspects** (incumbent choices, comments, prior diagnoses). Name no current file, module, metric, or failed patch.
2. **Blind Challenger:** Spawn one fresh read-only delegate given *only* the Clean Packet and instructed not to open the project. Ask for the most direct design today and the cheapest probe that would falsify its riskiest assumption. (If delegation is unavailable, write this before reading incumbent internals and flag it as anchored.)
3. **Crossover (Chesterton's Fence):** Inspect the incumbent (user-facing docs, code, tests, git history). Never call a deliverable out of scope or undeclared without checking the full docs. For each layer the challenger lacks, trace what forces it: forced by a real requirement, OS/runtime constraint, contract test, or incident -> keep or graft; disproved -> delete; unknown -> probe (a missing inline comment is not proof it is safe to delete).
4. **Discriminating Probe & Verdict:** Test the assumption that decides the winner (challenger's riskiest bet vs incumbent) on the same real input, even when the cause feels "known". Return one verdict plus what evidence would flip it:
   - **Replace:** every sourced invariant and declared deliverable holds and an entire layer disappears or the outcome improves materially. Stop patching what this deletes.
   - **Graft:** the incumbent holds; adopt only the named simplification or fix.
   - **Keep:** no material win or already at an external floor. State why in one line and fix any real defect; this is a success, not a failed audit (no deletion quota).
   - **Escalate:** unlocking the gain requires relaxing a sourced invariant or hits a high-stakes contested fork (ask the user or invoke `council`).

## Action & Handoff
- Bare `invert` or audit requests stay **read-only**.
- When edits are already authorized, execute from a recoverable commit under normal routing and risk-based review (fresh blind `xhigh` non-author signoff for destructive or large rewrites), verifying matched invariants and measured gain against the baseline. Ask before dropping user-visible behavior, data, or a public contract.
- For a stalled thread, hand off only the Clean Packet, verdict, and comparison SHA; strip dead-end patch history.
