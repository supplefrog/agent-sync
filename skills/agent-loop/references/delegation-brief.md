# Before dispatch: test the brief

Give the builder the outcome, inputs, delivery location, acceptance evidence and real constraints. Leave the method open. Test both sides of the boundary:

1. **False-Reject / Necessity:** Could a better solution meet the user's goal yet fail this instruction? Cut the instruction or restate the protected outcome.
2. **False-Accept / Sufficiency:** What is the cheapest visibly wrong result that still passes? Add the smallest observation that distinguishes it from success.
3. **Provenance / Who locked it?** For each hard limit cite the user, interface contract, safety rule, physical limit or measured baseline. An orchestrator hypothesis, preference, or prior-round constant is not a lock. Preserve explicit user method requirements even when alternatives work.

| Situation | Keep | Cut unless locked |
|---|---|---|
| Coding | Public API, failure behavior, reproducer and expected output | Library, helper names, patch order |
| 3D / visual match | Supplied plate for appearance, measured scale for contact, native crops for seams | Shader recipe, camera coordinates inferred from one view |
| Refactor | Observable behavior, compatibility fixtures, measured performance floor | Old module boundaries, mandatory design pattern |
| Clean slate | Audience, purpose, actual data, output path, safety bounds and observable proof bar | Inherited layout, palette, taste list, invented benchmark |
| After rejection | Original objection and rejected artifact; repair the test before rebuilding | Copying the preferred fix, banning one filename or preset |

Run the same contract on a valid control and the rejection:

```sh
python -B scripts/verify_gate.py contract.json --base-dir accepted
python -B scripts/verify_gate.py contract.json --expect-reject rejected
```

Both must exit 0. Check that the rejecting gate measures the objection. Use `--allow-missing` only when an omitted deliverable *is* the defect.
For `command_pass`, a failed check at exit 0 counts. For nonzero exits, match a completed failure summary (e.g. `reject_stderr_regex: "^FAILED [(]failures="`); use `reject_stdout_regex` for stdout and optionally restrict `reject_exit_codes`. Exit codes alone cannot distinguish crashes.

## One request: prevent a failed import from erasing saved data

- **Over:** Use a temporary SQLite table and rename it in a transaction.
- **Under:** Make imports safer. Run tests.
- **Good:** Import the supplied file with a corrupt last row. Report failure and prove the prior records survive a restart unchanged. A valid import must still replace them.

## Blind Brief-Auditor (copy into a fresh review)

```text
Authority: <original request, binding contracts, evidence>
Anonymous brief: <text>
Audit the brief, not the builder. Find a valid solution it rules out and a bad one it admits. Trace each lock to authority. Do not invent extra requirements.
Score 0–10: overspec_restraint (freedom of method), gate_completeness (observable proof against shortcuts), boundary_precision (clear sourced limits). For each blocker quote the clause or omission, authority and concrete counterexample. Put preferences in nits; do not deduct for them. Return only this JSON shape with your own scores and findings:
{"judge":"blind-auditor","criteria_scores":{"overspec_restraint":0,"gate_completeness":0,"boundary_precision":0},"blocking_issues":[],"nits":[]}
```
