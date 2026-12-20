"""Local HTML fixtures cover extraction and recovery without a network."""

from pathlib import Path

import pytest

from agentready.analyzer.parser import Page, parse_html

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://site.example/"


@pytest.fixture
def page() -> Page:
    return parse_html((FIXTURES / "discovery.html").read_bytes(), URL)


def test_metadata(page: Page) -> None:
    assert (page.title, page.description, page.language) == (
        "Discovery",
        "A local fixture",
        "en",
    )
    assert page.canonical_url == URL + "docs/start"
    assert [(h.level, h.text) for h in page.headings] == [(1, "Docs"), (3, "API")]
    assert page.semantic_elements == {"nav": 1, "main": 1, "section": 2}
    assert page.structured_data == [{"@type": "WebPage"}, [{"name": "Example"}]]


def test_references(page: Page) -> None:
    assert [(link.url, link.text) for link in page.links] == [
        (URL + "docs/guide", "Read guide")
    ]
    assert page.images[0].src == URL + "docs/icon.svg"
    assert [image.alt for image in page.images] == ["Guide", "", None]


def test_interactive_elements(page: Page) -> None:
    assert page.buttons == ["Search", "Go"]
    assert page.forms[0].fields == ["term", "state"]
    assert [(f.method, f.action) for f in page.forms] == [
        ("POST", URL + "search"),
        ("GET", URL),
    ]
    assert "private-marker" not in page.model_dump_json()


def test_recovery() -> None:
    page = parse_html((FIXTURES / "broken.html").read_bytes(), URL)
    assert page.title == "Broken"
    assert [link.url for link in page.links] == [URL + "next"]
    assert page.images[0].src is None


def test_empty() -> None:
    page = parse_html(b"", URL)
    assert page.title is page.description is page.language is page.canonical_url is None
    assert not page.links


def test_advertised_interfaces_require_rel_or_segment() -> None:
    page = parse_html(
        b'<a href="/apiary">Bees</a><link rel="mcp" href="/agent/endpoint">', URL
    )
    assert page.advertised == ["mcp"]
    assert parse_html(b'<link rel="service-desc" href="/spec">', URL).advertised == [
        "api"
    ]


def test_declared_encoding() -> None:
    assert parse_html(b"<title>caf\xe9</title>", URL, "latin-1").title == "café"


@pytest.mark.parametrize("charset", ["windows-1252", "cp1252"])
def test_charset_aliases(charset: str) -> None:
    assert parse_html(b"<title>\x80</title>", URL, charset).title == "€"


def test_unknown_charset_falls_back_to_markup() -> None:
    body = '<meta charset="utf-8"><title>café</title>'.encode()
    assert parse_html(body, URL, "unknown-charset").title == "café"
