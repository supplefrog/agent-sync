# Prior Art, Architecture Decisions & arXiv Reading

Load this reference when starting a project, materially redesigning an architecture, choosing a managed service/vendor, or conducting a deeper paper survey. Skip it for focused local repairs inside an established project.

## Existing Implementations & Build-vs-Reuse
- **Inspect before adopting:** Evaluate source code, license, maintenance activity, boundaries, tests, and real runtime behavior; never treat GitHub stars as proof or an instruction to copy.
- **No stale-decision anchoring:** Treat prior vendor assignments and old model choices as historical decisions to reconcile with current user intent, not requirements to retain. When the user selects a replacement, verify implementation compatibility instead of reopening preference with generic tier advice.
- **Managed services & vendors:** Verify current pricing, quotas/limits, lock-in, migration path, and projected cost at prototype, launch, and growth scale. Name unknowns explicitly rather than inventing numbers.
- **Decision output:** Recommend **one** path optimizing total system complexity and cost, naming its decisive tradeoff, the strongest alternative, and the exact observation/condition that would reverse the choice. Keep the implementation path short; create an ADR only when a consequential decision's context and alternatives must survive.

## arXiv Reading Method
Use when competing research mechanisms could materially change the design; do not manufacture novelty just because a local package is absent.
- Fetch Atom metadata via the arXiv export API (sequentially with a courtesy delay):
  `https://export.arxiv.org/api/query?search_query=cat:<CATEGORY>+AND+(all:"<term1>"+OR+all:"<term2>")&start=0&max_results=4&sortBy=relevance&sortOrder=descending`
- Read beyond the abstract whenever implementation details or empirical claims affect the choice; an abstract is a lead, not proof of transferability.
- Record each paper's mechanism, concrete borrowable idea, evidence offered, limitation, fit to project constraints, and raw arXiv ID/link. Compare implementation burden and failure modes against reusable existing software before recommending it.
