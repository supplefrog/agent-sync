# Workflow extraction

Rebuild a GUI, CLI, automation or agent workflow so someone can run it. Skip sales framing, sponsor copy, quizzes and lesson lint.

## Gather evidence

1. Watch the relevant demo directly first. A bare local screen recording with no description, chapters or links is enough. Full-video coverage is not required.
2. Use the transcript, description and chapters to find passages or settle ambiguity. Without native playback, pair captions with frames.
3. Check consequential commands, settings, limits and ordering against linked public primary sources (repos, docs, original posts). Upstream beats the creator's paraphrase; note where they differ.
4. Never bypass a paywall or scrape a paid community. Mark hidden or off-screen details **Unknown**; do not guess.

## Label each step once

- **Observed:** shown or stated in the recording. Always add a backticked source time, such as `04:12-04:30`.
- **Upstream:** verified in a linked primary source.
- **Reconstructed:** your minimal addition to make it work, including any safety, verification or stop condition the video lacks.
- **Unknown:** not visible, not stated or paywalled.

Label steps inline. Do not repeat the workflow in a second table.

## Make steps reproducible

For every step give the exact menu path or command, settings, typed values, order, and the expected state afterward. Inspect fast clicks and typed edits frame by frame, and separate typed input from the accepted result.

Use the smallest structure native to the user's tools. Collapse needless multi-skill sprawl and replace magic keywords with explicit triggers or commands.

For agent workflows:

- Freeze the checks before patching, so the builder cannot edit its own tests.
- Keep builder and reviewer separate.
- Enforce retry caps, stop and escalation conditions in code, not prose.

## Deliver

1. One short paragraph: the real mechanism, gaps and risks.
2. One ordered, labeled workflow with inputs, steps, outputs and checks.
3. The runnable artifact or template if requested, tested on a concrete case or dry run. Say what was not tested.
