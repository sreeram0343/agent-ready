"""Version two evaluation is conditional and evidence based."""

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import parse_html
from agentready.evaluation.readiness import evaluate
from agentready.evaluation.retrieval import compare_prices


def test_score_withheld_for_interstitial_and_empty_shell() -> None:
    for html in (
        b"<h1>Forbidden</h1>" + b"x" * 100,
        b'<div id="app"></div><script src="/bundle.js"></script>',
    ):
        page = parse_html(html, "https://site.example/")
        result = evaluate(CrawlReport(pages=[page], attempted=1))
        assert result.score is None and not result.trials
        assert "insufficient_evidence" in result.limitations


def test_no_free_points_for_optional_checks() -> None:
    body = b"<html lang=en><title>Developer documentation</title><main><h1>Installation</h1><p>Developer documentation for a public SDK library</p><code>pip install demo</code></main></html>"
    page = parse_html(body, "https://site.example/")
    result = evaluate(CrawlReport(pages=[page], attempted=1))
    checks = {c.category: c for c in result.checks}
    assert checks["structured_data"].state == "NOT_APPLICABLE"
    assert checks["retrieval"].state == "PASS" and result.task_success == 100
    assert checks["citation_readiness"].state == "FAIL"
    assert result.score is not None and result.score < 100
    assert "pip install demo" not in result.model_dump_json()
    page.scripted = True
    again = evaluate(CrawlReport(pages=[page], attempted=1))
    assert again.coverage < result.coverage and again.score == result.score


def test_partial_evidence_and_invalid_structured_data() -> None:
    page = parse_html(
        b'<h1>Account details</h1><button></button><script type="application/ld+json">{</script>',
        "https://site.example/",
    )
    checks = {
        c.category: c for c in evaluate(CrawlReport(pages=[page], attempted=2)).checks
    }
    assert checks["crawl_access"].state == "PARTIAL"
    assert checks["structured_data"].state == checks["accessibility"].state == "FAIL"


def test_compare_observed_prices() -> None:
    pages = [
        parse_html(text.encode(), "https://site.example/" + str(i))
        for i, text in enumerate(["$12", "£25", "$10"])
    ]
    assert compare_prices(pages[:2]) is None
    assert "lower" in compare_prices(pages).comparison
