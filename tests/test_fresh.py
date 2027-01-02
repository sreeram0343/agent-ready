"""Offline checks for the second live benchmark cohort."""

from collections import Counter
from urllib.parse import urlsplit

import pytest

from agentready.evaluation import fresh


def test_cohort_is_frozen_and_disjoint(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = fresh.cohort()
    assert len(cases) == 10
    assert Counter(c.task for c in cases) == {"product": 4, "heading": 4, "install": 2}
    assert all(urlsplit(c.url).scheme == "https" and c.expected for c in cases)
    monkeypatch.setattr(fresh, "DIGEST", "changed")
    with pytest.raises(ValueError, match="revision"):
        fresh.cohort()
