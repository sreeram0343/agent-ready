"""Audit the frozen labels independently of model predictions."""

from collections import Counter
from pathlib import Path


def test_disjoint_cases() -> None:
    seen = set()
    for name, count in (("development", 4), ("holdout", 2)):
        path = Path("src/agentready/evaluation") / (name + ".tsv")
        classes = Counter()
        for row in path.read_text(encoding="utf8").splitlines():
            label, task, answer, html = row.split("\t")
            assert task and answer and html not in seen
            assert answer == "-" or answer in html
            seen.add(html)
            classes[label] += 1
        assert len(classes) == 10 and set(classes.values()) == {count}
    assert len(seen) == 60
