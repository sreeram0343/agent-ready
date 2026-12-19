# Architecture and evaluation

## How a scan becomes a report

```mermaid
flowchart LR
    Web[Next.js dashboard] -->|Bearer header| API[FastAPI]
    API -->|Approved origin| Crawl[Bounded BFS crawler]
    CLI[Python CLI] --> Crawl
    Crawl --> Fetch[HTTPX transport]
    Fetch --> Parse[BeautifulSoup and lxml]
    Parse --> Score[Versioned rubric]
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
A failed page consumes the attempt budget. Only parsed pages enter the score,
so compare failure counts and coverage alongside score changes.

The API holds a process-local lock for one request and rejects concurrent
scans. It opens a short database transaction after crawling. A worker queue
and Redis become useful if scans must outlive requests or span processes.
There is no asynchronous job retry or multi-tenant isolation.

| Interface | Purpose |
| --- | --- |
| `POST /scans` | Send `{"url":"https://example.org","max_pages":3}` for an approved origin. A 201 response contains the saved snapshot. |
| `GET /scans?limit=20&offset=0` | Retrieve newest summaries first, up to 100 per request. |
| `GET /scans/{id}` | Read page paths, counts, scores and evidence by UUID. |
| `GET /health/live`, `GET /health/ready` | Probe process and database readiness without credentials. |
| `GET /docs` | Inspect FastAPI's generated schema outside production. |

Use an Authorization bearer header on all scan endpoints. The Next.js proxy
forwards the operator's token to the configured API. The browser retains it
only while connected. Report storage excludes HTML, query strings, extracted
free text and form values. Paths may still identify resources. Restrict the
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
delta. The site score uses all pages that succeeded in each run, so changing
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
in `agentready.public`. Its only other route is a liveness check. The
operator stack, bearer tokens, storage, browser automation and model providers
stay outside this request path. The shared crawler emits policy, download and
parse events into a per-request async queue. StreamingResponse sends newline-
delimited JSON, ending in a score from the shared summarizer or a safe error.
Closing the stream cancels the crawl. The client decodes UTF-8 across chunks,
buffers incomplete lines and never substitutes a sample for a failed scan.

CORS limits browser origins. Non-browser clients can supply arbitrary Origin
headers, so admission limits apply independently. DNS and connection checks
remain in the shared fetcher. The target validator additionally rejects IP
literals, custom ports and queries at entry. Public scans honor robots rules
and use the same-origin boundary for traversal and redirects.
