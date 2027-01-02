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
- [x] Provide a discovery CLI with human-readable and JSON reports.

## 3. Agent interaction and evaluation

- [x] Score discoverability and semantic structure with evidence for each finding.
- [x] Run reproducible navigation tasks in isolated Playwright sessions.
- [x] Measure task completion and classify failures against a labeled fixture set.
- [x] Add an LLM provider interface with an offline fake and evaluate suggestions
      against the deterministic baseline. Consider LangGraph for branching tasks
      and Qdrant for retrieval only if evaluation shows a benefit.

## 4. Delivery and operations

- [x] Persist scan history in PostgreSQL with SQLAlchemy and Alembic.
- [x] Expose scans and reports through FastAPI. Add Redis when background jobs need it.
- [x] Build the Next.js, TypeScript and Tailwind report view with evidence,
      prioritized fixes and comparisons across scans.
- [x] Package with Docker and verify local deployment, health checks,
      request logs, configuration rollback and data retention.
- [x] Automate checks with GitHub Actions.
- [x] Publish a reproducible demo, evaluation results and architecture notes.

## 5. Production hardening and public deployment

- [x] Bound API traffic and request bodies, and restrict production diagnostics.
- [x] Harden the operator dashboard proxy and browser response headers.
- [x] Build and test a separate public report viewer without operator access.
- [x] Deploy the viewer over HTTPS after CI and verify the live release.
- [x] Document the public URL, trust boundaries, monitoring and rollback.

## 6. Public scanning and product design

- [x] Isolate a bounded, stateless scan API and stream observed progress.
- [x] Redesign the interface and reports for light and dark screens.
- [x] Connect live scans and verify end-to-end behavior in a browser.
- [x] Publish the scanner on a free host and the frontend on Vercel.
- [x] Verify public live scans and document the deployment and limitations.

## 7. Evidence-based evaluation

- [x] Configurable page budgets, breadth-first sitemap discovery and partial coverage reports.
- [x] Add bounded rendering and representative sampling.
- [x] Classify sites and verify read-only retrieval tasks against observed evidence.
- [x] Score measured evidence separately from coverage and withhold sparse results.
- [x] Provide authenticated background job submission, polling, cancellation and stored results.
- [x] Report adaptive scores, limitations, coverage and recommendations.
- [x] Compare session reports, track changes and export JSON, CSV or printable PDF.
- [x] Require purpose and task evidence for scores and compare retrieval to sample order.
- [x] Evaluate labeled development and held-out cases and check the complete flow.
- [x] Freeze 40 development and 20 held-out synthetic HTML cases with explicit labels.
- [x] Measure the frozen evaluator against a separate 20-page challenge before error analysis.
- [x] Improve evidence retrieval from realistic HTML and repeat validation on 24 unseen cases.

## 8. Independent validation

- [ ] Obtain human-reviewed multilingual captures and measure score calibration.
- [ ] Distinguish ancillary charges from product prices and measure on fresh unseen cases.
- [ ] Test richer dynamic applications in isolated workers with network egress controls.
- [ ] Evaluate durable job recovery before scaling operator workers.

## 9. Gemini agentic reasoning

- [x] Integrate the official `google-genai` SDK with server-side env config,
      retries, timeouts, sliding-window rate limits, TTL/LRU caching, and token/cost tracking.
- [x] Add read-only AgentReady tools, nonce-guarded prompt-injection defenses,
      controlled multi-step tool loop, and independent grounding verification.
- [x] Expose authenticated `/ai/status`, `/scans/{id}/analyze`, and
      `/scans/{id}/assistant` endpoints plus CLI `--ai` and `--provider gemini`.
- [x] Add operator dashboard AI Audit & Assistant UI plus capability-gated
      public viewer AI panel for offline tests. Production public AI is disabled.
- [x] Enforce HMAC scan capability tokens, Turnstile hook, minimal public
      `/v1/ai/status`, persistent daily token ceiling, and structured JSON logs.
- [x] Cover accuracy, groundedness, tool allowlist, prompt-injection defense,
      failure modes, and graceful deterministic fallback with automated tests.

## Hardening release gate

- [x] Verify isolated challenge handling offline and test viewer version mismatch.
- [x] Verify durable quota races, restart and pause in disposable PostgreSQL.
- [x] Bound static crawl batches, connection pools and stored snapshot counts.
- [x] Check built metadata and recognizable credential formats offline.
- [ ] Verify provider terms, project quotas and hosted persistence with approval.
- [ ] Verify a coordinated live rollout and rollback after release approval.
- [ ] Reassess F1 through F7 after the [security gates](IMPLEMENTATION_TRACKER.md).

- [x] Separate page and check coverage and withhold unobservable task rates.
- [x] Prioritize task links within each BFS depth under time or page limits.
- [x] Report sitemap document outcomes and explain missing retrieval evidence.
- [x] Version proportional link and heading checks while retaining historical grades.
- [x] Resolve adjacent heading labels for lists, disclosures and links. Reject delivery costs.
- [x] Wait for delayed hydration and a quiet DOM within a bounded replay window.
- [x] Verify hydrated links in a fresh Chromium context with no network access.
- [x] Separate external product and price references from single-page task predictions.
- [x] Add opt-in read-only Chromium checks for a single JavaScript disclosure or tab.
- [x] Capture bounded same-origin CSS to verify hidden panels during opt-in checks.
- [x] Prioritize price-bearing card headings within each crawl depth.
- [x] Verify product headings against identifiers, title, stock and price evidence.
- [x] Broker one operator-approved, same-origin JSON GET in a disposable browser check.
- [x] Add opt-in cross-domain field checks with separate directed and planner results.
- [x] Plan bounded secondary tasks from content structure without changing core site scoring.
- [x] Corroborate single-product JSON-LD and microdata with visible heading evidence.
- [x] Seal and run a second ten-host field cohort using the unchanged nine-site grader.
