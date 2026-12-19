"""Validate ground truth separately from measured task completion."""

import json
from pathlib import Path

import pytest

from agentready.evaluation.__main__ import main
from agentready.evaluation.benchmark import DEFAULT_SUITE, Suite, summarize
from agentready.evaluation.navigation import Outcome, Run


def test_real_suite(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["label_accuracy"] == 1
    assert data["completion_rate"] == pytest.approx(2 / 7)
    assert data["results"]["setup"]["clicks"] == 2
    assert data["results"]["hidden-path"]["clicks"] == 1
    assert len(data["failures"]) == 5


def test_mismatched_labels() -> None:
    suite = Suite.model_validate_json(DEFAULT_SUITE.read_bytes())
    runs = {key: Run(outcome=Outcome.TIMEOUT) for key in suite.cases}
    report = summarize(suite, runs)
    assert report.completed == report.label_accuracy == 0
    assert report.failures == {"timeout": 7}
    runs.pop("contact")
    with pytest.raises(ValueError):
        summarize(suite, runs)


@pytest.mark.parametrize("data", [b"invalid", b'{"pages":{},"cases":{}}'])
def test_invalid_suite(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "suite.json"
    path.write_bytes(data)
    assert main(["--suite", str(path)]) == 2
