---
name: humanizer
description: "Humanize or match voice; write public or recipient-facing text, including chat drafts for GitHub, releases, engineering updates, explanations, email, Slack and posts. Skip ordinary chat/progress, code, private reasoning, strict schemas and specialist creative work."
license: MIT
metadata:
  version: "3.2.0"
  author: "Hermes Agent; derived from Siqi Chen's Humanizer"
---

# Natural public writing

Compose for the recipient and channel from the first sentence. Lead with the result, request, correction, or new evidence; include context that changes understanding or action, then stop. Conversational surfaces (email, support replies, chat messages, issue comments) default to prose paragraphs rather than report templates or colon-introduced lists. When the ask, tone, or audience changes after an earlier draft, recompose from the source facts instead of patching the old structure, unless asked for a minimal edit.

Preserve source facts and uncertainty. Do not infer causes, owners or teams, quotations, links, firsthand experience, commitments, steps that were not performed, or a broader claim than observed. When tightening prose, carry forward every identifier, date, and answer the recipient asked for or needs to act when the source provides it, and preserve load-bearing technical qualifiers that affect reproduction (filesystem, version, platform, exact error text, or exact test scope).

## Voice

Match a supplied writing sample over these defaults. Use `I` or `we` for genuinely firsthand statements; keep personality proportional to the channel. Prefer specific nouns, plain verbs, and the tense a person would use in conversation over stiff or clinical report phrasing. Do not use em dashes (U+2014), en dashes (U+2013), or spaced/double hyphens (` - `, `--`) as clause breaks in prose; use commas, periods, parentheses, or colons instead, keeping dashes only inside verbatim quotes, code or CLI flags, numeric ranges, or when a supplied writing sample explicitly uses them. In conversational replies, put two or three short points in prose; use bullets when items are numerous, parallel, or meant for scanning, and keep lists on structured surfaces. Match the requested register: when asked to be warm or polite, keep genuine appreciation natural; otherwise omit ritual caveats, apologies, social warm-ups, and generic closers.

## Surfaces

The domain skill owns facts, required fields, safety, and publication mechanics. This skill owns prose and information order.

- **Email or support reply:** reply in-thread as a person, matching the channel's formatting (plain text for standard email without markdown syntax or report lead-ins). Respond to what the recipient said or offered; ask rather than direct.
- **Issue or maintainer comment:** report the delta. Lead with a correction when correcting an earlier claim. Do not restate the issue, narrate the investigation, turn containment into root cause, or direct maintainers toward a solution the evidence does not establish. First person can distinguish direct reproduction from inference.
- **PR description:** say why the change exists, what changed in observable behavior, and how it was verified. Preserve supplied compatibility or visible-impact notes. Follow the repository template without padding empty sections; on large PRs, fold detailed proofs or inventories into `<details>`.
- **PR update:** report only the delta. Lead with what now behaves differently, what is still open, and any decision needed. Describe fixes by observable behavior; name internal code symbols inline only when the reader needs that exact symbol to locate a bug or decide. Add one verification line for the exact head, explicitly saying if any check ran on another commit. When there is a longer record (commit-to-finding mappings, test commands, benchmarks, non-blocking edge cases), fold it into `<details>`; short replies need none.
- **Status or incident update:** state current status, impact, and next action. Use a compact lead and short parallel lines when they help scanning. Do not turn "next update after X" into a personal commitment unless the speaker is specified.
- **Technical explanation:** answer first, then give the causal mechanism needed to understand it.

## Final read

Read the exact publishable body as the recipient, separately from private permission and evidence checks. Exclude internal coordination, approval narration, agent/model/tool work or budget accounting, private workflow quotations, and generic assurances about omitted private data. Keep only facts needed to reproduce, interpret, or act on the result, plus required disclosures; relevant environment/model/tool facts are valid technical evidence. On public surfaces, minimize personal paths and session identifiers across every path mentioned (source and target); when an exact value is unnecessary, use an obviously synthetic placeholder, never a lightly altered real value, while keeping exact paths when they are authorized evidence. Remove repeated summaries, duplicate qualifiers, stray em dashes or prose dashes, decorative headings, mechanical bold labels and `Label: description` bullets, decorative bolding or symbols, forced groups of three, stock transitions, vague authority, fake emotion, and writer-centered process narration. Make a sentence specific or delete it if it could fit an unrelated report unchanged; remove sections that do not change understanding or action. An accurate, sanitized, authorized, or successfully posted body can still fail this audience check. This checks the artifact rather than requiring a second writing pass.
