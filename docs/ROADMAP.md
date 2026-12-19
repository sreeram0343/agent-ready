# AgentReady roadmap

Mark a milestone complete when its behavior is verified. Add technology as
the corresponding need appears.

## 1. Python foundation

- [x] Package the project under `src/` with Python 3.11+ and an entry point.
- [x] Configure settings, logging and application exceptions.
- [x] Establish pytest regression tests, Ruff checks and contributor instructions.
- [x] Validate and normalize website URLs offline with tested failure cases.

## 2. Website discovery

- [x] Build an HTTPX fetcher with request deadlines, size limits and typed errors.
      Check resolved destinations at connection time and on every redirect.
- [x] Extract typed page metadata, navigation, forms, images, landmarks and
      JSON-LD from HTML, including malformed fixtures.
- [x] Bound breadth-first crawling by origin, robots rules, page budget and concurrency.
- [ ] Provide a discovery CLI with human-readable and JSON reports.
- [ ] Score discoverability and semantic structure with evidence for each finding.

## 3. Agent interaction and evaluation

- [ ] Run reproducible navigation tasks in isolated Playwright sessions.
- [ ] Measure task completion and classify failures against a labeled fixture set.
- [ ] Add an LLM provider interface with an offline fake and evaluate suggestions
      against the deterministic baseline. Consider LangGraph for branching tasks
      and Qdrant for retrieval only if evaluation shows a benefit.

## 4. Delivery and operations

- [ ] Expose scans and reports through FastAPI and persist history in PostgreSQL
      with SQLAlchemy and Alembic. Add Redis when background jobs need it.
- [ ] Build the Next.js, TypeScript and Tailwind report view with evidence,
      prioritized fixes and comparisons across scans.
- [ ] Automate checks with GitHub Actions, package with Docker and verify
      deployment, health checks, observability and rollback.
- [ ] Publish a reproducible demo, evaluation results and architecture notes.
