# Workflow-extraction mode

Use this mode instead of the teaching-lesson template when the user wants to reconstruct an operational workflow, automation, or agent pattern from a video (ignore sales framing, sponsor copy, community promos, teaching/retention quizzes, and `lint_lesson.py`).

## Source & epistemic boundaries

1. Start from the title, description, chapters, supplied transcript, and every public source linked there. Read transcript segments only where needed for operational mechanics; do not force full-video coverage.
2. Inspect linked public primary sources (repos, docs, original posts) before reconstructing; upstream source beats creator paraphrase.
3. Never bypass or scrape paid communities. Mark paywalled or off-screen details as **Unknown** rather than inferring them.
4. Label each element cleanly without duplicating the workflow in a second summary table: **Observed** (shown/stated publicly), **Upstream** (verified in linked source), **Reconstructed** (minimal safe addition), or **Unknown** (paywalled/hidden).

## Operational reconstruction rules

- Reproduce behavior with the smallest coherent host-native structure; collapse arbitrary multi-skill sprawl and replace magic-keyword hooks with explicit triggers or commands.
- When the video relies on self-authored tests or self-grading, freeze immutable checks before patching, keep builder and reviewer distinct, and enforce bounded retries plus explicit stop/escalation conditions in code rather than prose.
- Label every safety, verification, or stop-condition addition as reconstructed rather than a video claim.

## Output

Keep it concise and directly runnable:
1. One short paragraph covering the real mechanism and concrete gaps/risks.
2. One ordered workflow (stages, inputs, artifacts, executable gates, retry cap, and stop condition), annotated with Observed / Upstream / Reconstructed / Unknown.
3. The requested runnable artifact or template when authorized, verified on a concrete test or dry run.
