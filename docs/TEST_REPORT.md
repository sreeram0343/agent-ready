# Hardening verification

Through 82d1fcd on main, Python 3.13 increased from 274 to 286 passing tests.
No scoring rules changed. The following checks exited successfully in local
development or the linked disposable environment.

| Check | Evidence |
| --- | --- |
| npm --prefix web test, npm --prefix web run check and Pyright | 15 web tests passed, both type checkers clean |
| python -m pytest -q | 286 passed including retention, request IDs, SSRF, scope cleanup, crawler and mock AI cases |
| ruff check . and ruff format --check . | Passed |
| npm --prefix web run build:public and python scripts/check_public.py | Chromium at 375 and 1280 pixels, metadata without JavaScript, version mismatch, quota fallback |
| python scripts/check_challenge.py | Offline widget fixture build with PUBLIC_TURNSTILE_SITE_KEY=fixture, both layouts. Rebuild with the variable unset afterwards |
| python scripts/check_secrets.py | Tracked checkout and web/dist signatures only. Does not cover Git history or all credentials |
| python scripts/check_stack.py | [Disposable CI stack](https://github.com/sreeram0343/agent-ready/actions/runs/53163894744) at 8bca8bb passed concurrent PostgreSQL admission, restart and pause |

Use a clean checkout with locked dependencies and Chromium installed.
Use synthetic data only. Never point integration tests at an operator database.
The static browser check mocks scanner responses. It cannot certify the
deployed backend. The [operations guide](OPERATIONS.md) separates approved
live checks from local tests.

## Retrieval validation after crawl prioritization

Run `python -m agentready.evaluation.accuracy` against the checked-in HTML splits.
The 20 holdout fixtures returned 14/14 adaptive answers and six correct
abstentions on direct queries. On the 24 validation fixtures classification
precision was 1.0, recall 0.9130 and F1 0.9545 with zero false positives.
Direct queries answered 13/18 correctly. Adaptive tasks answered 12/18.
Repeated outputs matched on all 24. These small single-document tests do
not measure live site coverage, browser interaction or provider inference.

### Label context regression

After inspecting validation misses, reran the unchanged fixtures using
`python -m agentready.evaluation.accuracy`. Adaptive correct answers rose
from 12 to 15 of 18 and direct answers from 13 to 16. Both false answer
counts fell from one to zero. Classification F1 remained 0.9545.
Holdout and challenge retained 14/14 and 15/15 adaptive answers.
These are regression results after error analysis. A fresh blind sample
is needed to estimate generalization.

### Chromium validation with public HTML

Local Playwright tests used a maximum of three pages, one concurrent
fetch, two rendered pages and a 38-second crawl deadline. HTTPX fetched
public content under robots and destination policy. Browser replay used
only captured resources. No form submissions or provider calls were made.

| Target | Observed evidence |
| --- | --- |
| https://sreeram0343.github.io/agent-ready/ | One page. Text rose from 191 to 201 characters. No eligible link pair. |
| https://quotes.toscrape.com/js/ | Three pages. Seed text rose from 68 to 1419 characters. Browser link check succeeded. Publication date unobserved. |
| https://docs.python.org/3/ | Three pages. Chromium reached /3/using/index.html and verified its heading after correcting inline spacing. One script unavailable. No installation command observed. |

These are individual observations on changing websites. Run
`python -m agentready.evaluation` for the controlled seven-case navigation
suite. Both positive journeys succeeded and five designed obstacles produced
their expected outcomes. Outcome agreement was 7/7. This does not measure
live JavaScript event handlers or arbitrary browser task success.

### External catalog protocol

Run `python -m agentready.evaluation.blind` explicitly, outside CI. Use the
first five catalog cards on Books to Scrape, in source order. The budget
is six sequential page attempts including the seed. A separate direct
test visits the same five detail URLs individually under the same policy.
Stop on restrictions. The initial discovery trial missed all five products,
which motivated the separate direct protocol. Compare exact product
titles and GBP prices. The agent only sees each individual detail page.
Grade after prediction, retain missing cases and publish a reference digest.
This tests two tasks on one external template. The source can change and
catalog consistency does not establish independent human agreement.

The first paired run reached 0/5 reference pages via discovery. Direct
visits verified 5/5 prices and abstained on all five names. No wrong
answers were emitted. Catalog SHA-256 for that run was
`d54ab10e0c296a28a7656353e08e55b104bcfccf71adb09929afe53ddec2221d`.

### Active JavaScript checks

Each run used fresh policy-checked content and `--probe-panel --json`.
Chromium executed handlers in a disposable environment. The single click
could only reveal local content. These are observations, not independent
accuracy estimates. Accordion and automatic tabs informed development.

| Public document | Observation |
| --- | --- |
| [W3C accordion](https://www.w3.org/WAI/ARIA/apg/patterns/accordion/examples/accordion/) | disclosure_revealed |
| [W3C automatic tabs](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/examples/tabs-automatic/) | tab_revealed |
| [W3C manual tabs](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/examples/tabs-manual/) | tab_revealed |
| [Radix UI tabs](https://www.radix-ui.com/primitives/docs/components/tabs) | change_unverified |

The last two pages were checked after the implementation was fixed. A missing
transition can reflect incomplete offline resources. Do not interpret it as a
website defect. No accessibility score changes depend on this observation.

### Product discovery and identity regression

On the same catalog digest and six-page discovery budget, coverage changed
from 0/5 to 5/5 after card prioritization. Detail visits still abstained on
names until the identifier check. Both routes then matched 5/5 names and
5/5 prices. The catalog now informs development and is a regression set.
The 24-case validation split retained 15/18 adaptive answers and zero false
answers. These results do not establish performance on other stores.

### Server-backed hydration

For the Quotes to Scrape scrolling page, a fresh Chromium run without the
JSON allowance extracted 5 passages (74 characters). With one approved
`/api/quotes?page=1` read, Chromium received an XHR 200 and extraction rose
to 75 passages (1425 characters). Both runs found four links. This validates
initial hydration. A separate local fixture tests a click-triggered read,
cookie isolation, rejected writes and redirects, and a rate-limited response.

### Cross-domain field trial

Run `python -m agentready.evaluation.field` explicitly. The nine URLs,
tasks and candidate answers were fixed before the first run. The planner
sees the page alone. A second pass receives the task but no answer.
Grading compares exact case-insensitive strings. If an expected span is
absent from sampled text, mark the reference unconfirmed. A match tests
text retrieval only. These author-selected cases lack independent human
adjudication. Live content may drift, so compare passage digests before
interpreting changes. The original book catalog is excluded.

| Host | Task | Directed | Adaptive |
| --- | --- | --- | --- |
| Scrapeme | Product | Abstained | Abstained |
| Demoblaze | Product | Missing | Missing |
| Flask | Install | Match | Match |
| pytest | Install | Abstained | Abstained |
| Requests | Install | Match | Match |
| GOV.UK | Heading | Match | Not planned |
| W3C | Heading | Match | Match |
| IANA | Heading | Match | Not planned |
| OpenLearn | Heading | Missing | Missing |

First run totals were five directed and three adaptive matches across nine
targets. Seven documents were analyzed. OpenLearn policy could not be
verified. Demoblaze yielded no parsed document. Neither was retried outside
the crawler. A heading match on W3C came from the unknown-purpose fallback.
No extraction rules were changed after observing these outcomes.

### Nine-site regression after planning and product changes

The unchanged field runner returned six directed and six adaptive matches
out of nine targets, previously five and three respectively. The seven
retrieved passage digests matched the earlier run. Scrapeme now matched
the product name, and GOV.UK and IANA now matched the directed heading
through the planner too. pytest abstained. Demoblaze and OpenLearn remained
missing. This comparison is a regression check, not blind validation.

### Second field cohort

Run `python -m agentready.evaluation.fresh` for the second ten-host check.
The cases and candidate answers were fixed locally before implementation.
SHA-256 of the CRLF-normalized manifest is
`2e1d760e844e7ad8c84d3859171cb66199773b08a6191ac33dec3fd0d5180d16`.
The first run used the evaluator from f7e044a and the unchanged field grader.
See [the recorded rows and passage hashes](FIELD_RESULTS.jsonl).
No tuning followed this run. The author supplied the labels, so independent
human review is still needed. Reruns are regression evidence.

| First-run result | Directed | Adaptive |
| --- | ---: | ---: |
| Match | 3 | 2 |
| Mismatch | 1 | 1 |
| Not planned | 0 | 1 |
| Reference unconfirmed | 1 | 1 |
| Missing | 5 | 5 |

Lush and PyPI matched in both modes. Mozilla matched only the directed
heading request. Django differed from the expected command. Exact matching
can reject valid alternatives. Adafruit's expected string was absent from
sampled passages. Raspberry Pi and Britannica returned 403. Policy was
unavailable for Automation Exercise, USA.gov and the UN. Of four new
product targets only one yielded a confirmed reference. This is insufficient
to estimate general product accuracy or a blind improvement over baseline.
