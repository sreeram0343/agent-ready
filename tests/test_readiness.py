"""Version two evaluation is conditional and evidence based."""

from agentready.analyzer.crawler import CrawlReport, Outcome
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


def test_partial_retrieval_and_comparison_do_not_inflate_score() -> None:
    pages = [
        parse_html(
            f"<h1>Online shop</h1><p>Buy your next product online with free delivery</p><a href='/cart'>Cart</a><p>Price: ${cost}</p>".encode(),
            f"https://site.example/{cost}",
        )
        for cost in (30, 10)
    ]
    report = evaluate(CrawlReport(pages=pages, attempted=2))
    trial = next(t for t in report.trials if t.task == "price")
    assert trial.comparison and "lower" in trial.comparison
    assert len(report.trials) == 3
    assert report.task_success == report.task_coverage == 33.33
    check = next(c for c in report.checks if c.category == "retrieval")
    assert check.state == "PARTIAL" and check.fraction is None
    assert "1/3 tasks verified" in check.evidence


def test_interstitials_and_redirect_aliases_excluded_from_access() -> None:
    screen = parse_html(
        b"<h1>Bot challenge</h1><p>Please enable JavaScript and cookies to continue.</p>",
        "https://site.example/challenge",
    )
    blocked = evaluate(CrawlReport(pages=[screen], attempted=1))
    assert blocked.score is None and not blocked.trials
    assert "suspected_access_screen" in blocked.limitations
    page = parse_html(b"<main>Content here</main>", "https://site.example/info")
    partial = evaluate(
        CrawlReport(
            pages=[page, screen],
            attempted=3,
            urls=[Outcome(path="/alias", outcome="redirected")],
        )
    )
    check = next(c for c in partial.checks if c.category == "crawl_access")
    assert check.state == "PASS" and check.evidence.startswith("1/1")
    assert check.paths == ["/challenge"]


def test_single_word_match_does_not_assign_a_sector() -> None:
    page = parse_html(
        b"<h1>Find a route</h1><p>Explore public footpaths and mountain trails near lakes.</p>",
        "https://site.example/",
    )
    result = evaluate(CrawlReport(pages=[page], attempted=1))
    assert result.classification == "unknown" and result.score is None
    assert "purpose_uncertain" in result.limitations


def test_no_score_for_documentation_without_task_evidence() -> None:
    page = parse_html(
        b"<h1>API documentation</h1><p>Read the developer guide for the latest SDK and API details.</p>",
        "https://site.example/",
    )
    result = evaluate(CrawlReport(pages=[page], attempted=1))
    assert result.classification == "documentation" and result.score is None
    assert "no_observable_task_target" in result.limitations


def test_unobservable_tasks_are_not_failures() -> None:
    page = parse_html(
        b"<title>University admissions</title><h1>University</h1><p>Students explore courses and degree programs at the university.</p>",
        "https://school.example/",
    )
    result = evaluate(CrawlReport(pages=[page], attempted=1))
    assert result.classification == "education"
    assert result.task_coverage == 0
    assert result.task_success is None and result.score is None


def test_secondary_tasks_depend_on_structure_not_verified_answers() -> None:
    from agentready.evaluation.retrieval import task_plan

    page = parse_html(
        b"<h1>Permit office</h1><p>Fee $12</p>", "https://site.example/permits"
    )
    assert task_plan("government", [page]) == ("service", "heading")
    assert task_plan("documentation", [page]) == ("install",)
    page.buttons = ["Add to basket"]
    assert task_plan("documentation", [page]) == ("install", "product", "price")
    page.buttons = []
    report = evaluate(CrawlReport(pages=[page], attempted=1))
    assert report.score is None


def test_install_signal_on_mixed_site() -> None:
    from agentready.evaluation.retrieval import task_plan

    page = parse_html(
        b"<h2>Installation</h2><code>npm install widget</code>",
        "https://site.example/sdk",
    )
    assert task_plan("saas", [page]) == ("feature", "price", "install")
