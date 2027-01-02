# How AgentReady measures compatibility

## Experiment version 2.2

Sample up to `SAMPLE_PAGES` parsed pages (default 12, range 1–50), cycling
through first path segments. Exclude suspected access screens and empty pages
from retrieval. Score crawl access across attempts, excluding redirect aliases
and suspected interstitials. An exhausted frontier means there are no more
queued candidates. It cannot establish that every URL was found.

The cached classifier uses binary TF-IDF features from 40 development cases.
It sums squared cosine similarities for matches of at least 0.18. Require two
supporting terms and a 1.2× lead over a runner-up. A separate marketplace rule
looks for seller and transaction signals together. The vocabulary is English.

| Purpose | Tasks |
| --- | --- |
| Commerce and marketplaces | Product, price and availability |
| SaaS | Feature and price |
| Documentation | Installation command |
| Portfolio | Project and skills |
| Education | Course and admission requirements |
| Blog and news | Main heading and marked date |
| Government | Service |
| Corporate | Industry |
| Unknown | Heading only, with no site score |

The planner chooses tasks before searching. Each reads up to five snapshots,
ranking path and title matches with hints from links already inspected.
The verifier re-reads the proposed passage and checks context, syntax and
HTML field relationships. Page text cannot issue commands. Traces retain
paths, one-based passage numbers, answer digests, rejected candidates and
latency. This local workflow consumes zero provider tokens and incurs no
model fees. The optional comparison orders amounts with matching currency
markers without assuming item equivalence or awarding extra points.

The first supporting page in unranked sample order supplies a baseline.
A budget miss is measurable if that search finds support. Both searches
use the same verifier, so neither establishes independent answer correctness.
Only the separate offline Playwright experiment measures a browser click.
Replay uses captured HTML and approved same-origin scripts. Dynamic API
requests and third-party assets are unavailable. Use an isolated worker
with restricted egress for untrusted scripts.

## Denominators

- Each numeric category is a fraction of observations passing the check.
  PASS means all passed, FAIL means none passed and PARTIAL means mixed
  results. UNKNOWN has no numeric value. NOT_APPLICABLE is excluded.
- Readiness is 100 times the unweighted mean of available fractions.
  Require a known purpose, one measurable task, one usable page with at
  least 40 passage characters and at least four numeric categories.
- Coverage is numeric categories divided by eligible categories. Missing
  measurements lower coverage without subtracting points.
- Task success is withheld if no trial has observable evidence. Otherwise it reports verified trials divided by planned trials, a lower bound. Task coverage
  is observable targets divided by those same trials. Both are null without
  trials. Incomplete retrieval can be PARTIAL with a null fraction when
  some targets cannot be verified. Compare the measured categories and
  sample paths before interpreting changes between releases.

The rubric checks parsed attempts, one main and H1, title and language,
metadata overlap with body words, extractable text, alt attributes and
control labels, parseable nonempty JSON-LD, named internal links, initial
text before replay, browser navigation and retrieval. Optional checks apply
only to relevant pages. Citation checks use canonical and title on editorial,
documentation, government and education pages, plus a time element for news
and blogs. These are proxies. A marked date may describe an event. The
checks cannot establish search visibility, full accessibility or schema
validity. API and MCP advertisements and optional llms.txt observations
carry no points. Advertised tools are never invoked.

## Reproducing the results

Run `python -m agentready.evaluation.accuracy`. Each synthetic TSV row
contains a class, query, expected visible answer or dash for abstention,
and HTML. The production planner runs before the reference query is given
to a separate retrieval run. Exact matches are measured over answerable
queries. Only the labeled question per page has ground truth.

| Split | Cases | Class precision / recall / F1 | Supplied query | Adaptive plan | Correct abstentions |
| --- | ---: | --- | ---: | ---: | ---: |
| Development, in sample | 40 | 100% / 100% / 100% | 28/28 | 28/28 | 12/12 |
| Original holdout | 20 | 100% / 100% / 100% | 14/14 | 14/14 | 6/6 |
| Layout challenge after fixes | 20 | 100% / 100% / 100% | 15/15 | 15/15 | 5/5 |
| Final validation | 24 | 100% / 91.30% / 95.45% | 13/18 | 12/18 | 5/6 |

Classification is micro-averaged over known purposes. A wrong known prediction
is a false positive. A missed known purpose is a false negative. Version 2.2
had zero classification false positives and missed two marketplace labels.
One delivery charge was accepted as a product price on final validation.
All four splits repeated the same class and answer decisions on two runs
in one process. Timing is excluded.

These 104 synthetic English pages are assistant-authored. The original
holdout resembles training data. Separate agents without access to the
implementation or prior examples authored the challenge and validation
sets independently. At commit `acdf928` the blind challenge produced
3/15 adaptive answers and one incorrect price. Parser changes were informed
by those errors, so the challenge is now regression data. The validation
file was sealed before the 2.2 evaluation at `3ce6a6d` and used only after
freezing that revision. Further tuning requires fresh test data.

These results measure single-page classification and extraction. Independent
human labels, multilingual website captures, multiple browser runs and
calibration against real task outcomes are needed for broader claims.

### Page rubric 1.1

Each link contributes to text coverage. Each adjacent heading pair contributes
to outline continuity. Both checks grant proportional credit and require
complete coverage to pass. Category weights remain unchanged. Version 1.0
reports retain binary checks. Equal structural evidence can still tie.
Page grades do not determine the separate site evaluation.

### Supplemental task selection

The planner can append two distinct tasks before retrieval. Purchase buttons
suggest product and price, setup headings or paths with package-manager terms
suggest installation, and individual government or corporate subpages suggest
identifying the page topic. Task statistics include all trials. Only the
original purpose-specific tasks contribute to the 2.2 site rubric and its
minimum evidence test. Compare historical task rates only for matching plans.

When product metadata supplies a unique name, a matching primary heading
and an extracted passage must support it. The verifier reads top-level
Product objects and JSON-LD graph members, plus name properties scoped to
a Product in microdata. Multiple distinct names prevent heading-based
identification. Structured data alone cannot verify the answer.
