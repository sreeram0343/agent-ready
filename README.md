# AgentReady

[Analyze a website](https://agentready-sreeram.vercel.app/) · [Deployment guide](docs/OPERATIONS.md)

[![Verify AgentReady](https://github.com/sreeram0343/agent-ready/actions/workflows/verify.yml/badge.svg)](https://github.com/sreeram0343/agent-ready/actions/workflows/verify.yml)

AgentReady helps teams find website changes that make pages easier for agents
to discover and understand. Scan an approved site, inspect the evidence behind
each score, and compare results across releases. A separate offline benchmark
tests whether browser tasks actually reach their intended destinations.

![Synthetic report showing score change, priority fixes and page evidence](docs/dashboard.png)

## Use the public scanner

Enter a website you have permission to test and choose **Analyze**.
Use the final address, including the correct hostname and trailing slash.
Omit private paths, query parameters, credentials and custom ports.
The free scanner checks robots.txt and reads static HTML on same-origin pages.
Set `MAX_PAGES=unlimited` (default) or a budget from 1 to 100. The public
scan deadline and transfer safeguards still apply. The first request after inactivity may take a minute.
Select a score bar for context, expand a fix for affected paths, or select
a page to review its evidence. Inspect **Agent trace** for the paths read
and evidence accepted. Compare up to ten recent scans in the current tab.
Reloading clears public history. Export a report as JSON, CSV or Print / PDF.
The JSON export is a dashboard snapshot. Local import uses CLI JSON.

Choose **View demo report** to explore both synthetic Atlas snapshots or choose **Open report** to inspect an
AgentReady CLI report in your browser. To generate a report after Python
setup, run the following from the repository root for a site you have
permission to scan.

```powershell
$url = Read-Host "Approved public website URL"
.\.venv\Scripts\python.exe -m agentready $url --json | Set-Content -Encoding utf8 report.json
```

The viewer accepts UTF-8 JSON up to 5 MiB with at least one scored page.
It uses the file's modification date and displays one imported report at
a time. Close the report to return to the examples. The file stays in the
browser. Persistent history requires the private
[operator stack](docs/OPERATIONS.md#private-operator-stack).

## Try the operator dashboard locally

With Node.js 22.18+ and npm, run the following from the repository root.

```powershell
npm.cmd --prefix web ci
npm.cmd --prefix web run dev -- --hostname 127.0.0.1
```

Open http://127.0.0.1:3000. Under **Scan history**, compare the two synthetic
Atlas reports. The score climbs from 71.11 to 80.00 across the same five
pages. Open the first fix to see the three pages still missing a language
declaration. Select `/support` in **Page evidence** to inspect its other issues.
The demo uses no credentials, database or external website requests.

- [Run the full stack, check health and roll back](docs/OPERATIONS.md)
- [Architecture, interfaces and evaluation results](docs/ARCHITECTURE.md)
- [Development roadmap](docs/ROADMAP.md)

## Python setup

Use Python 3.11+ from the repository root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
```

## Website discovery

Run these PowerShell commands from the repository root. Use a public website
you have permission to crawl. Supply its final origin, including HTTPS where
applicable. Cross-origin redirects are blocked, including changes of scheme.

```powershell
$url = Read-Host "Approved public website URL"
.\.venv\Scripts\agentready.exe $url --max-pages 5 --concurrency 2
.\.venv\Scripts\python.exe -m agentready $url --max-pages 5 --json
```

The crawler reads robots.txt before requesting static HTML. Only 404 or 410
means no policy. Other errors stop the scan. It follows links breadth-first
through internal links and sitemap indexes. Optional isolated CLI replay
uses `RENDER_PAGES` with Chromium. Replay waits up to 2.5 seconds for
DOM stability after document load. The crawler can test one eligible link
between captured pages in a fresh, script-disabled context. This verifies
the snapshot path and visible heading. It cannot exercise live application
handlers, authenticated flows or API-backed interactions. The public service always disables replay.
The page limit counts attempts,
including failed pages. Robots and redirect requests have separate limits.
See `.env.example` for timeouts, response sizes and defaults.

JSON includes page details, failures and totals. Query strings are removed from
reported URLs and JSON-LD is summarized by count. Use public content only,
avoid credential-bearing URLs and review extracted text before sharing it.
Exit codes are 0 for at least one successful page, 1 for no successful pages
and 2 for input or setup errors. Check the failure list even after exit 0.

Run the offline suite and code checks with
`.\.venv\Scripts\python.exe -m pytest -q`, `.\.venv\Scripts\ruff.exe check .`
and `.\.venv\Scripts\ruff.exe format --check .`.

## AI availability and data handling

The public service runs deterministic scans. Production disables public
AI and sharing, issues no corresponding capability and needs no provider
key. The viewer checks the backend contract before offering AI actions.
A challenge verifies a scan submission only. It does not grant AI access.

The private operator dashboard can request analysis of stored evidence.
Gemini is disabled by default. A key alone cannot unlock it. Keep the
environment switches and database switch off. The CLI has no persistent
quota ledger and uses local fallback. Scores are independent of provider output.
See the [security controls](docs/SECURITY.md), [operating limits](docs/COST_ANALYSIS.md)
and [verification record](docs/TEST_REPORT.md) before considering integration.

## Interpreting scores

Both scan formats include version 1.1 page scores. Discoverability checks title,
description, canonical URL and the share of links with text. Semantics checks language,
a single main landmark and one nonempty H1. It also checks heading jumps and
missing alt attributes when those checks apply. Link text and heading continuity receive
proportional credit within their categories. The two categories contribute equally to page diagnostics.
The [2.2 site rubric](docs/SCORING.md) measures sampled evidence and task
completion separately from coverage. A dash means insufficient evidence.
Run `python -m agentready.evaluation.accuracy` to reproduce the 104 synthetic cases.

## Browser tasks

After installing the project, run `python -m playwright install chromium`
in the activated environment. Windows can also use installed Edge when
Playwright Chromium is absent. Run `python -m pytest tests/test_navigation.py`.
Each task gets a fresh offline browser context. The runner follows up to
ten exact accessible link names on supplied HTML snapshots and verifies
the destination path and visible heading. Scripts, live requests, popups
from targeted links, downloads and form submissions are outside this workflow.

Run `python -m agentready.evaluation` for the built-in benchmark or add
`--json` for machine-readable outcomes. Use `--suite path/to/suite.json` to
replay your own trusted local fixtures. Copy the format in
[`suite.json`](src/agentready/evaluation/suite.json). Each case names the
links to click from the start path (default `/`), destination path, expected
heading and outcome label. Use non-sensitive identifiers and static HTML.

Completion counts successful journeys. Label accuracy counts correct outcomes
including intentional failures. The seven-case regression suite expects two
successes and five distinct failures. Exit 0 means all labels agree, 1 means
a mismatch and 2 indicates a setup or input problem. This small suite does
not estimate performance across public websites.

## Comparing suggestions offline

Run `python -m agentready.evaluation --suggestions --json` to compare fix
selection on the same snapshots, in fixture order. Omit `--json` for text.
The deterministic baseline lists every failed check in rubric order. The
offline fake selects up to three fixes, prioritizing links and headings.
An async `LLMProvider` adapter receives sorted rule IDs and observations only.
It returns a JSON list of IDs. The evaluator rejects duplicates and unsupported
IDs and uses the rubric's action text. A timeout or malformed reply retains
the baseline and records a provider error.

Precision is accepted selections divided by proposals. Recall is accepted
selections divided by failed checks. First-choice agreement compares the
first accepted fix to the baseline's first fix on pages with failures.
Undefined rates are null. This evaluates selection and ordering, without
assessing generated prose or calling a hosted model. The default fixtures
yield 11 accepted proposals out of 11, covering 11 of 17 failed checks
with first-choice agreement on one of four pages.

### Read-only JavaScript check

Run `python -m agentready APPROVED_URL --probe-panel --json` locally with
sandboxed Chromium. The CLI limits this mode to one seed page. It fetches
fresh HTML, same-origin scripts and up to six same-origin stylesheets
(2 MB retained CSS) under crawler policy, then clicks at most
one eligible non-form button inside a disposable offline context with the
site's JavaScript active. No direct browser networking, authenticated state
or form submissions are required. A tab or disclosure must change its ARIA
state and reveal a previously hidden nonempty panel at the same URL.
Check `interactive_outcome` separately from navigation and readiness.
CSS-dependent controls and server-backed interactions can remain unverified.
The public service does not enable this mode.

For a known public read-only endpoint, add one exact same-origin path.
For example, run
`python -m agentready https://quotes.toscrape.com/scroll --probe-panel --read-json "/api/quotes?page=1" --json`.
Only approve a GET you know has no side effects. The page can trigger
one fresh, cookie-free HTTPX read under robots and destination checks.
No redirects or browser-supplied credentials are forwarded. Only a numeric
page parameter is allowed. The response must be a JSON object or array
within 256 KiB. The CLI records `json_read` separately from panel success.
The rendered content can appear in reports, so never approve sensitive data.

### Live field benchmarks

Run `python -m agentready.evaluation.field` for the nine-host static
trial and `python -m agentready.evaluation.blind` for the catalog regression.
Both make public requests and are excluded from automated tests.
See [test results and limitations](docs/TEST_REPORT.md).

Run `python -m agentready.evaluation.fresh` for the separate ten-host
cohort. Its manifest digest and [initial results](docs/FIELD_RESULTS.jsonl)
are retained for comparison. The original nine-host runner is unchanged.
