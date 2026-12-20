"""Run actual Chromium interactions against in-memory documents."""

import asyncio

import pytest
from pydantic import ValidationError

from agentready.evaluation.navigation import Outcome, Task, browser_session, navigate

TASK = Task(links=["Help", "Start"], destination="/guide", heading="Guide")
PAGES = {
    "/": '<a href="/help" aria-label="Help">?</a>',
    "/help": '<a href="/guide">Start</a>',
    "/guide": "<h1>Guide</h1>",
}


def test_browser_isolation() -> None:
    async def exercise() -> None:
        async with browser_session() as browser:
            for replacement, expected in [
                (PAGES["/"], Outcome.SUCCESS),
                ("<p>Help</p>", Outcome.MISSING),
                (PAGES["/"] * 2, Outcome.AMBIGUOUS),
                ('<a href="https://other.invalid/">Help</a>', Outcome.BLOCKED),
                ('<a href="/unknown">Help</a>', Outcome.BLOCKED),
                ('<a href="/help" download>Help</a>', Outcome.BLOCKED),
            ]:
                result = await navigate(browser, TASK, {**PAGES, "/": replacement})
                assert result.outcome == expected
                assert result.clicks == (2 if expected == Outcome.SUCCESS else 0)
                assert not browser.contexts
            wrong = TASK.model_copy(update={"destination": "/help"})
            absolute = {**PAGES, "/": '<a href="https://site.example/help">Help</a>'}
            assert (
                await navigate(browser, TASK, absolute, origin="https://site.example")
            ).outcome == Outcome.SUCCESS
            assert (await navigate(browser, wrong, PAGES)).outcome == Outcome.WRONG_PAGE
            hidden = {**PAGES, "/guide": "<h1 hidden>Guide</h1>"}
            assert (
                await navigate(browser, TASK, hidden)
            ).outcome == Outcome.WRONG_HEADING
            assert (
                await navigate(browser, TASK, PAGES, timeout=0)
            ).outcome == Outcome.TIMEOUT
            assert not browser.contexts

    asyncio.run(exercise())


@pytest.mark.parametrize("labels", [[], ["x"] * 11, [" "]])
def test_bounded_tasks(labels: list[str]) -> None:
    with pytest.raises(ValidationError):
        Task(links=labels, destination="/", heading="Home")
