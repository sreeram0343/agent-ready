"""Test provider isolation, malformed replies and measured coverage."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from agentready.analyzer.parser import parse_html
from agentready.analyzer.scoring import score_page
from agentready.evaluation.__main__ import main
from agentready.evaluation.suggestions import OfflineFake, compare, evaluate_suggestions

CARD = score_page(
    parse_html(
        b"<title>private-marker</title>", "https://site.example/?q=private-marker"
    )
)


def test_provider_boundary() -> None:
    provider = AsyncMock()
    provider.suggest.return_value = '["main","main","title","private-marker"]'
    result = asyncio.run(compare(CARD, provider))
    assert result.rejected == 3
    assert [s.rule for s in result.suggestions] == ["main"]
    assert "private-marker" not in result.model_dump_json()
    evidence = provider.suggest.await_args.args[0]
    assert "private-marker" not in repr(evidence)
    assert all(set(item.model_dump()) == {"rule", "observation"} for item in evidence)


@pytest.mark.parametrize("reply", ["invalid", "{}", "[42]", "x" * 4097])
def test_bad_provider_output(reply: str) -> None:
    provider = AsyncMock()
    provider.suggest.return_value = reply
    result = asyncio.run(compare(CARD, provider))
    assert result.provider_error and result.baseline and not result.suggestions


def test_unavailable_provider() -> None:
    provider = AsyncMock()
    provider.suggest.side_effect = RuntimeError("private-marker")
    report = asyncio.run(evaluate_suggestions({"/": "<main></main>"}, provider))
    assert report.provider_errors == 1
    assert report.precision is None and report.recall == 0
    assert "private-marker" not in report.model_dump_json()


def test_timeout() -> None:
    provider = AsyncMock()

    async def stalled(*args: object) -> str:
        await asyncio.sleep(2)
        return "[]"

    provider.suggest.side_effect = stalled
    assert asyncio.run(compare(CARD, provider, timeout=0.01)).provider_error


def test_no_findings() -> None:
    provider = AsyncMock()
    pages = {
        "/": """<html lang=en><title>T</title><meta name=description content=D>
    <link rel=canonical href="/"><main><h1>Title</h1><a href="/">Home</a></main>"""
    }
    report = asyncio.run(evaluate_suggestions(pages, provider))
    provider.suggest.assert_not_awaited()
    assert report.precision is report.recall is report.first_choice_agreement is None


def test_metrics() -> None:
    provider = AsyncMock()
    provider.suggest.return_value = '["title","title","unknown","main"]'
    report = asyncio.run(evaluate_suggestions({"/": ""}, provider))
    assert report.precision == 0.5
    assert report.recall == pytest.approx(2 / 7)
    assert report.first_choice_agreement == 1


def test_offline_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--suggestions", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["pages"]) == 4
    assert data["precision"] == 1
    assert 0 < data["recall"] < 1
    assert 0 < data["first_choice_agreement"] < 1
    assert data["provider_errors"] == 0


def test_fake_is_reproducible() -> None:
    assert asyncio.run(compare(CARD, OfflineFake())) == asyncio.run(
        compare(CARD, OfflineFake())
    )
