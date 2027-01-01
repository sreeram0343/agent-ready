# Architecture and evaluation

## How a scan becomes a report

```mermaid
flowchart LR
    Web[Next.js dashboard] -->|Bearer header| API[FastAPI]
    API -->|Approved origin| Crawl[Bounded BFS crawler]
    CLI[Python CLI] --> Crawl
    Viewer[Static dashboard] -->|POST| Public[Public scan stream]
    Public --> Crawl
    API --> Jobs[Cancellable process-local jobs] --> Crawl
    Crawl --> Fetch[HTTPX transport]
    Fetch --> Parse[BeautifulSoup and lxml]
    Parse --> Sample[Round-robin path sampling]
    Fetch --> Replay[Optional offline Chromium replay] --> Parse
    Sample --> Classify[TF-IDF purpose classifier]
    Classify --> Retrieve[Purpose-specific snapshot retrieval]
    Retrieve --> Verify[Check source passage and context]
    Verify --> Score[Versioned rubric]
    Score -->|NDJSON| Viewer
    Score --> API
    Score --> CLI
    API -->|SQLAlchemy| DB[(PostgreSQL)]
    Fixtures[Local HTML fixtures] --> Browser[Offline Playwright]
    Browser --> Labels[Outcome comparison]
    Fixtures --> Parse
    Score --> Fake[Offline fix selection]
```

The CLI can run without storage. The server requires an operator token and
a migrated database. A server scan must start at an explicitly approved
origin. The crawler also enforces robots rules, same-origin navigation,
DNS checks at connection time and limits on transfers and redirects.
A failed page consumes the attempt budget and affects crawl access.
Compare failure counts and [coverage](SCORING.md) alongside score changes.

The operator API holds a process-local lock for one crawl and rejects concurrent
scans. It opens a short database transaction after crawling. A worker queue
and Redis become useful if scans must outlive requests or span processes.
There is no asynchronous job retry or multi-tenant isolation.

| Interface | Purpose |
| --- | --- |
| `POST /jobs` | Same approved origin and optional 1–100 page budget as scans. Returns 202 with id, state, scan_id and error. |
| `GET /jobs/{id}` | Poll running, saving, completed, cancelled or failed. Read the completed scan by scan_id. |
| `DELETE /jobs/{id}` | Cancel a running job. Returns 409 once saving starts or the job ends. |
| `POST /scans` | Send `{"url":"https://example.org","max_pages":3}` for an approved origin. A 201 response contains the saved snapshot. |
| `GET /scans?limit=20&offset=0` | Retrieve newest summaries first, up to 100 per request. |
| `GET /scans/{id}` | Read page paths, counts, scores and evidence by UUID. |
| `GET /health/live`, `GET /health/ready` | Probe process and database readiness without credentials. |
| `GET /ai/status` | Report non-secret Gemini configuration, model, cache size and usage counters. |
| `POST /scans/{id}/analyze` | Run Gemini's multi-step tool loop and grounding verifier on a stored scan without modifying its score. |
| `POST /scans/{id}/assistant` | Answer a contextual operator question grounded in one stored scan, with graceful deterministic fallback. |
| `GET /docs` | Inspect FastAPI's generated schema outside production. |

The last 100 job statuses are process-local. Only saved results survive restart.
Use an Authorization bearer header on all operator scan and job endpoints. The Next.js proxy
forwards the operator's token to the configured API. The browser retains it
only while connected. Report storage excludes HTML, query strings, extracted
passages and form values. Short validated amounts, dates and availability
values may appear. Paths may still identify resources. Restrict the
allowlist to public sites and use the [operations guide](OPERATIONS.md).

## Reproduce the dashboard

Run from the root after Python setup in an activated environment.

```powershell
python scripts/build_demo.py
git diff --exit-code -- web/app/demo.json
npm.cmd --prefix web test
npm.cmd --prefix web run check
npm.cmd --prefix web run build
```

The generator scores two revisions of five synthetic pages. The second adds
descriptions, main landmarks and language declarations and removes some
unlabeled images. The dashboard groups failures by rule and orders them by
page count. The first prior scored report with the same origin supplies the
delta. Site scoring samples successful pages and measures crawl access, so changing
the page set can change the delta independently of an HTML improvement.

With the local web server running, run `python scripts/check_web.py` to test
the controls at 1280px and 375px. Set CAPTURE_DEMO to 1 to regenerate the
README image from the offline example.

## Regression results

```powershell
python -m agentready.evaluation --json
python -m agentready.evaluation --suggestions --json
```

| Experiment | Observed result | Interpretation |
| --- | --- | --- |
| Navigation | 2 of 7 tasks completed | The other five cases deliberately exercise failure handling. |
| Label agreement | 7 of 7 | The runner detected missing or ambiguous links, an offsite target, a wrong destination and a missing heading. |
| Fix precision | 11 of 11 proposals accepted | Every selected rule corresponded to a failed check. |
| Fix recall | 11 of 17 failed checks covered | The offline fake selects at most three fixes per page. |
| First-choice agreement | 1 of 4 pages | The fake prioritizes navigation over the rubric's default order. |

The labeled suite uses four static documents and exact accessible names.
Browser contexts cannot fetch the live site or execute page scripts.
The fix experiment measures selection against the rubric with a deterministic
fake. It cannot establish the quality of a hosted model, the effectiveness of
a remediation, or the likelihood of success on an arbitrary website.

## Verification

GitHub Actions checks Python 3.11 and 3.14 with Chromium, runs Ruff, regenerates
the demo, tests and builds the web app, and exercises the Docker stack in a
disposable project. The deployment check verifies report retention after an
API credential change and rollback. A destructive database restore and a
public cloud deployment are outside the check.

The public release is a separate static build. It imports the shared React
report component and synthetic data. Its entry point has no dependency on
the operator page or server routes. The build checks the source allowlist
and attaches SHA-384 integrity hashes to both assets. See the
[public deployment guide](OPERATIONS.md#public-viewer) for verification.

## Public scanning

The browser posts an approved URL directly to the Render FastAPI factory
in `agentready.public`. Operator routes (`/scans`, `/jobs`, `/docs`) remain
disabled (`404`). The production scanner issues no AI or sharing capability.
The offline test harness uses scoped HMAC-SHA256 capabilities on successful
scans only, with a 900-second lifetime, constant-time comparison and a shared
per-scan allowance across AI operations. Each operation resolves the server
snapshot. Arbitrary client reports are rejected. Origin filtering is separate
from authorization. A configured Turnstile verifier checks tokens before
crawling. The optional isolated window sends the token over a random
same-origin channel. Server verification binds the viewer hostname and
agentready_scan action. Live provider validation remains outstanding.

The operator client uses [durable reservations](SECURITY.md). Public status
contains only availability and model. Rate limits and snapshot caches remain
process-local. Use a single worker even with a Redis URL configured.

Send JSON with a single `url` (and optional `turnstile_token`) field to
`POST /v1/analyze` from an allowed origin. The response carries
`X-Request-ID` and newline-delimited JSON. Read each `stage` through scoring,
classification, task checks and verification. Terminal `complete` includes a
scan with nullable score. Terminal `error` can include a partial
scan and message even on HTTP 200. Respect HTTP 429 and Retry-After.
Closing the stream cancels the crawl. The client decodes UTF-8 across chunks,
buffers incomplete lines and never substitutes a sample for a failed scan.

CORS limits browser origins. Non-browser clients can supply arbitrary Origin
headers, so admission limits apply independently. DNS and connection checks
remain in the shared fetcher. The target validator additionally rejects IP
literals, custom ports and queries at entry. Public scans honor robots rules
and use the same-origin boundary for traversal and redirects.
