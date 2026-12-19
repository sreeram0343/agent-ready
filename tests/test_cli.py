"""Exercise the full command with an offline HTTPX site."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agentready.cli import main

if TYPE_CHECKING:
    from conftest import Site

URL = "https://site.example/"


def test_text(site: "Site", capsys: pytest.CaptureFixture[str]) -> None:
    site.routes["/"] = (
        Path(__file__).parent / "fixtures" / "discovery.html"
    ).read_text(encoding="utf-8")
    assert main([URL, "--max-pages", "1", "--concurrency", "1"]) == 0
    output = capsys.readouterr().out
    assert "Discovery" in output and "H1 Docs" in output
    assert "images=3" in output and "succeeded=1" in output
    assert site.calls == ["/robots.txt", "/"]


def test_json_partial(site: "Site", capsys: pytest.CaptureFixture[str]) -> None:
    site.routes.update(
        {
            "/": '<a href="/bad?token=private-marker">Oops</a><script type="application/ld+json">{"token":"private-marker"}</script>',
            "/bad": 503,
        }
    )
    assert main([URL + "?key=private-marker", "--json", "--max-pages", "2"]) == 0
    output = capsys.readouterr()
    assert "private-marker" not in output.out + output.err
    data = json.loads(output.out)
    assert data["failed"] == data["succeeded"] == 1
    assert data["pages"][0]["structured_data_count"] == 1
    assert data["failures"][0]["status"] == 503


@pytest.mark.parametrize("args", [["--max-pages", "0"], ["--concurrency", "21"]])
def test_invalid_limits(
    site: "Site", capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    assert main([URL, "--json", *args]) == 2
    assert "error" in json.loads(capsys.readouterr().out)
    assert not site.calls


def test_private_input(site: "Site", capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["https://user:private-marker@site.example/"]) == 2
    output = capsys.readouterr()
    assert "private-marker" not in output.err + output.out
    assert not site.calls


def test_empty_scan(site: "Site", capsys: pytest.CaptureFixture[str]) -> None:
    site.routes["/robots.txt"] = "User-agent: *\nDisallow: /"
    assert main([URL, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["blocked"] == 1


def test_robots_error(site: "Site", capsys: pytest.CaptureFixture[str]) -> None:
    site.routes["/robots.txt"] = 503
    assert main([URL, "--json"]) == 2
    assert "robots" in json.loads(capsys.readouterr().out)["error"]
