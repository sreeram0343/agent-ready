"""Evaluate a labeled snapshot suite without showing labels to the runner."""

from collections import Counter
from pathlib import Path

from pydantic import BaseModel, Field, model_validator

from agentready.evaluation.navigation import (
    Outcome,
    Run,
    Task,
    browser_session,
    navigate,
)

DEFAULT_SUITE = Path(__file__).with_name("suite.json")


class Case(BaseModel, extra="forbid"):
    task: Task
    expected: Outcome


class Suite(BaseModel, extra="forbid"):
    """All cases share the same immutable input documents."""

    pages: dict[str, str] = Field(min_length=1, max_length=100)
    cases: dict[str, Case] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_cases(self) -> "Suite":
        for name, case in self.cases.items():
            if not name.isascii() or not name.replace("-", "").isalnum():
                raise ValueError("Use short alphanumeric case names.")
            if case.task.start not in self.pages:
                raise ValueError("Missing starting snapshot.")
        return self


class Result(Run):
    expected: Outcome


class Benchmark(BaseModel):
    results: dict[str, Result]
    completed: int
    completion_rate: float
    label_accuracy: float
    failures: dict[str, int]


def summarize(suite: Suite, runs: dict[str, Run]) -> Benchmark:
    """Count every case once. Expected failures still reduce completion."""
    if runs.keys() != suite.cases.keys():
        raise ValueError("Expected exactly one result per case.")
    results = {
        key: Result(expected=suite.cases[key].expected, **run.model_dump())
        for key, run in runs.items()
    }
    failures = Counter(
        r.outcome.value for r in results.values() if r.outcome != Outcome.SUCCESS
    )
    total = len(results)
    completed = total - failures.total()
    matches = sum(r.expected == r.outcome for r in results.values())
    return Benchmark(
        results=results,
        completed=completed,
        completion_rate=completed / total,
        label_accuracy=matches / total,
        failures=dict(failures),
    )


async def evaluate(suite: Suite) -> Benchmark:
    """Use sequential trials to avoid browser contention distorting timeouts."""
    runs = {}
    async with browser_session() as browser:
        for key, case in suite.cases.items():
            runs[key] = await navigate(browser, case.task, suite.pages)
    return summarize(suite, runs)
