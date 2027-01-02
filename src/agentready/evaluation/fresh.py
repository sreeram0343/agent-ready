"""One-shot field cohort. Keep predictions and grading identical to field.py."""

import asyncio
import json
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from agentready.evaluation.field import CASES, Case, run_case

DIGEST = "2e1d760e844e7ad8c84d3859171cb66199773b08a6191ac33dec3fd0d5180d16"


def cohort() -> tuple[Case, ...]:
    """Verify the normalized pre-run case manifest before any network request."""
    source = Path(__file__).with_name("fresh_cases.tsv").read_text(encoding="utf-8")
    if sha256(source.replace("\n", "\r\n").encode()).hexdigest() != DIGEST:
        raise ValueError("Unexpected field cohort revision")
    cases = tuple(Case(*line.split("\t")) for line in source.splitlines())
    hosts = {urlsplit(case.url).hostname for case in (*CASES, *cases)}
    if len(hosts) != len(CASES) + len(cases):
        raise ValueError("Repeated field host")
    return cases


async def main() -> None:
    """Keep missing and unconfirmed outcomes visible in every run."""
    for case in cohort():
        result = await run_case(case)
        print(json.dumps({"url": case.url, "task": case.task, **result}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
