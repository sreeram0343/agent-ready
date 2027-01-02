"""External references are unavailable to the agent during inference."""

import pytest

from agentready.analyzer.parser import parse_html
from agentready.evaluation.blind import ROOT, grade, predict, references


def test_external_labels_and_missing_predictions() -> None:
    listing = "".join(
        f'<article class="product_pod"><h3><a href="catalogue/{n}" title="Title {n}">short</a></h3><p class="price_color">&#163;10.00</p></article>'
        for n in range(5)
    )
    labels = references(listing)
    with pytest.raises(ValueError):
        references(listing.replace("price_color", "changed"))
    urls = list(labels)
    scores = grade(
        labels,
        {urls[0]: labels[urls[0]], urls[1]: {"product": "incorrect"}, urls[2]: {}},
    )
    assert scores["product"] == dict(
        correct=1, wrong=1, abstained=1, missing=2, total=5
    )
    assert scores["price"]["abstained"] == 2
    assert predict([parse_html(listing.encode(), ROOT)]) == {}


def test_blind_policy_stop(site) -> None:
    import asyncio

    from agentready.evaluation.blind import benchmark

    site.routes["/"] = "".join(
        f'<article class="product_pod"><h3><a href="catalogue/{n}" title="Book">short</a></h3><p class="price_color">&#163;10.00</p></article>'
        for n in range(5)
    )
    site.routes["/catalogue/0"] = 429
    result = asyncio.run(benchmark())
    assert result["stop"] == "rate_limited"
    assert site.calls.count("/catalogue/0") == 1
    assert result["direct"]["price"]["missing"] == 5
