"""Run the offline AgentReady evaluation suite."""

import argparse
import asyncio
import sys
from pathlib import Path

from agentready.core.exceptions import AnalysisError
from agentready.evaluation.benchmark import DEFAULT_SUITE, Suite, evaluate
from agentready.evaluation.suggestions import OfflineFake, evaluate_suggestions


def main(argv: list[str] | None = None) -> int:
    """Return a nonzero status for a label disagreement or invalid input."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=DEFAULT_SUITE)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--suggestions",
        action="store_true",
        help="Compare offline fix selection instead of running navigation",
    )
    args = parser.parse_args(argv)
    try:
        suite = Suite.model_validate_json(args.suite.read_bytes())
        if args.suggestions:
            comparison = asyncio.run(evaluate_suggestions(suite.pages, OfflineFake()))
            if args.json:
                print(comparison.model_dump_json(indent=2))
            else:
                for index, page in enumerate(comparison.pages, 1):
                    print(
                        "Snapshot",
                        index,
                        "baseline",
                        ", ".join(page.baseline) or "(none)",
                    )
                    for fix in page.suggestions:
                        print(" ", fix.rule, fix.action)
                for name, value in comparison.model_dump(exclude={"pages"}).items():
                    print(name, value if value is not None else "n/a")
            return 1 if comparison.provider_errors else 0
        report = asyncio.run(evaluate(suite))
    except (OSError, ValueError):
        print("Unreadable or invalid evaluation suite.", file=sys.stderr)
        return 2
    except AnalysisError as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        for key, result in report.results.items():
            print(
                key,
                result.outcome.value,
                f"(expected {result.expected.value}, clicks {result.clicks})",
            )
        print(
            f"Completed {report.completed}/{len(report.results)} ({report.completion_rate:.1%})"
        )
        print(f"Label accuracy {report.label_accuracy:.1%}")
    return 0 if report.label_accuracy == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
