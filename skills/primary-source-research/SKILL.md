---
name: primary-source-research
description: Verify disputed, fast-moving, or consequential external technical claims (specs, RFCs, APIs, licenses, runtime behavior) against canonical primary sources, or compare existing implementations, architectures, and papers before starting or redesigning a project. Skip routine local coding.
license: MIT
compatibility: Requires web or repository access.
metadata:
  author: supplefrog
  version: "1.2.0"
---

# Primary-Source Research

Use when a decision depends on current external facts, implementations, or competing technical approaches. Optimize precision before coverage.

## Research contract

Define the decision, claim set, freshness requirement, and stopping condition. Separate evidence-backed facts from user-supplied judgment criteria.

## Source order

Prefer the closest authoritative artifact for each claim:

1. source code, specification, standard, API schema, dataset, or paper;
2. owner documentation, release notes, issue tracker, benchmark method, or maintainer statement;
3. direct practitioner evidence with reproducible artifacts;
4. secondary analysis;
5. catalogs, search snippets, social posts, and videos.

Lower tiers are useful for discovery, not proof: trace their factual claims and cited mechanisms upstream before relying on them.

## Iterative loop

### 1. Map the question

Break the decision into answerable claim buckets. Identify likely source owners, canonical repositories, exact product names, and synonyms.

### 2. Search in bounded passes

Run a small first pass across independent source families, tracking URL, source tier, claim, version/date, and unresolved gaps.

Follow promising secondary results upstream. When documentation omits behavior or decision-relevant failure modes, inspect shipped artifacts (source, manifests, releases, tests, issues) or run a focused check.

Stop broadening once new searches produce no decision-changing evidence.

### 3. Verify claims

For material claims, capture the exact supporting passage, code path, test, or observed result. Check version and date, and link version-sensitive claims to the exact tag, commit, or versioned artifact examined so evidence stays traceable as sources change. Distinguish:

- **documented:** owner or specification states it;
- **implemented:** current source or shipped artifact contains the mechanism;
- **verified:** observed in a live or reproducible check (include the setup and result needed to reproduce it, e.g., version, command, and observed output for a runtime check);
- **inferred:** conclusion or estimate drawn from the evidence.

Prefer two independent sources for high-impact claims when no single canonical artifact is decisive.

### 4. Compare mechanisms

Normalize candidates against the user's outcome rather than marketing categories. Compare mechanism, compatibility, operating cost, security surface, maintenance, reversibility, and evidence quality, treating popularity only as a lead or maintenance signal.

### 5. Synthesize for action

Lead with the decision and the evidence that could change it. Cite canonical URLs beside claims, clearly label material inferences separate from direct observations, and state uncertainty, missing evidence, and concrete falsification conditions. Cut trivia that does not affect the decision while retaining operational or compatibility failure modes.

## Stopping rules

Stop when decision criteria are covered by current primary evidence, credible alternatives and contradictions are resolved or bounded, and another search is unlikely to change the action. Do not stop merely because the first credible result agrees with the hypothesis.

## Failure modes

- citing a search result or summary when the canonical source is reachable;
- counting derivative articles as independent evidence;
- confusing documentation, shipped implementation, live verification, and inference;
- reusing an old benchmark against a changed model or runtime;
- collecting sources without updating the decision, or presenting breadth as confidence.

## Architecture, prior art & paper surveys

For a new project, material redesign, vendor/managed-service comparison, or deeper arXiv paper survey, read [prior art and arXiv checks](references/prior-art-and-arxiv.md) on demand.
