"""No public network access in regression tests."""

import asyncio
from urllib.parse import urlsplit

from agentready.analyzer.parser import parse_html
from agentready.evaluation.field import CASES, Case, compare, run_case


def test_distinct_hosts_and_hidden_labels() -> None:
    assert len({urlsplit(c.url).hostname for c in CASES}) == len(CASES)
    url = "https://site.example/"
    page = parse_html(b"<h1>Help</h1><p>Other</p>", url)
    result = compare(Case(url, "heading", "HELP"), page)
    assert result["direct"] == "match"
    assert compare(Case(url, "heading", "Other"), page)["direct"] == "mismatch"
    changed = compare(Case(url, "heading", "Unavailable"), page)
    assert changed["direct"] == "reference_unconfirmed"
    assert changed["passages_sha256"] == result["passages_sha256"]
    assert "Help" not in str(result)


def test_field_retains_denied_page(site) -> None:
    site.routes["/robots.txt"] = "User-agent: *\nDisallow: /"
    result = asyncio.run(run_case(Case("https://site.example/", "heading", "Home")))
    assert result["direct"] == result["adaptive"] == "missing"
    assert site.calls == ["/robots.txt"]
