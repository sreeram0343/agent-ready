"""Check the scoring contract independently of crawling."""

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import parse_html
from agentready.analyzer.scoring import score_page
from agentready.cli import _report

URL = "https://site.example/"
GOOD = b"""<html lang="en"><title>Guide</title><meta name="description" content="Intro">
<link rel="canonical" href="/"><main><h1>Start</h1><a href="/">Home</a></main>"""


def test_complete_page() -> None:
    card = score_page(parse_html(GOOD, URL))
    assert card.overall == card.semantics == card.discoverability == 100
    assert len(card.findings) == 7
    assert all(f.evidence and f.recommendation is None for f in card.findings)


def test_empty_page() -> None:
    card = score_page(parse_html(b"", URL))
    assert card.overall == 0
    assert all(f.evidence and f.recommendation for f in card.findings)


def test_optional_checks() -> None:
    card = score_page(parse_html(GOOD + b'<h3>Details</h3><img alt=""><img>', URL))
    assert card.semantics == 60 and card.overall == 80
    failures = {f.rule: f.evidence for f in card.findings if not f.passed}
    assert failures == {
        "alt": "1 of 2 images missing alt",
        "heading_order": "1 skipped heading levels",
    }


def test_evidence_does_not_copy_content() -> None:
    page = parse_html(b"<title>private-marker</title><main></main><main></main>", URL)
    card = score_page(page)
    assert "private-marker" not in card.model_dump_json()
    assert card.overall == 12.5
    assert card == score_page(page)


def test_site_average() -> None:
    pages = [parse_html(GOOD, URL), parse_html(b"", URL + "empty")]
    assert _report(CrawlReport(pages=pages))["site_score"] == 50
    assert _report(CrawlReport())["site_score"] is None


def test_proportional_checks_and_legacy_replay() -> None:
    from agentready.analyzer.scoring import Scorecard

    scores = []
    for count in (1, 2, 3):
        body = GOOD + b'<a href="/guide"></a>' * count
        card = score_page(parse_html(body, URL))
        assert card.version == "1.1"
        scores.append(card.overall)
    assert 100 > scores[0] > scores[1] > scores[2]
    partial = score_page(parse_html(GOOD + b"<h3>Topic</h3><h4>Example</h4>", URL))
    assert partial.semantics == 87.5
    legacy = Scorecard(version="1.0", findings=partial.findings)
    assert legacy.semantics == 75
