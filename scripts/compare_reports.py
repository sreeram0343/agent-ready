"""Compare two AgentReady CLI JSON reports and gate CI on regressions [F2]."""

import argparse
import json
from pathlib import Path
from typing import Any


def _failed_rules_by_path(report: dict[str, Any]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for page in report.get("pages", []):
        path = page.get("url") or page.get("path") or "/"
        score = page.get("score") or {}
        failed = {
            f["rule"] for f in score.get("findings", []) if not f.get("passed", True)
        }
        if failed:
            result[path] = failed
    return result


def compare_reports(
    current: dict[str, Any],
    baseline: dict[str, Any] | None = None,
    *,
    min_score: float | None = None,
    max_drop: float | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Return (passed, markdown_summary, structured_diff)."""
    cur_score = current.get("site_score")
    base_score = baseline.get("site_score") if baseline else None
    delta = (
        round(cur_score - base_score, 2)
        if cur_score is not None and base_score is not None
        else None
    )

    new_failures: list[tuple[str, str]] = []
    if baseline is not None:
        base_map = _failed_rules_by_path(baseline)
        cur_map = _failed_rules_by_path(current)
        for path, rules in sorted(cur_map.items()):
            for rule in sorted(rules - base_map.get(path, set())):
                new_failures.append((path, rule))

    reasons: list[str] = []
    if min_score is not None and (cur_score is None or cur_score < min_score):
        reasons.append(f"Site score {cur_score} is below min_score {min_score}.")
    if max_drop is not None and delta is not None and delta < -abs(max_drop):
        reasons.append(
            f"Site score dropped by {abs(delta)} points (max allowed {abs(max_drop)})."
        )

    passed = not reasons
    lines = [
        "### AgentReady PR Gate",
        "",
        f"- **Current score:** `{cur_score if cur_score is not None else 'withheld'}`",
    ]
    if base_score is not None:
        lines.append(f"- **Baseline score:** `{base_score}` (delta: `{delta:+}`)")
    if new_failures:
        lines.append(f"- **New failing checks:** {len(new_failures)}")
        for path, rule in new_failures[:15]:
            lines.append(f"  - `{path}` → `{rule}`")
    if reasons:
        lines.append("")
        lines.append("**Gate failed:**")
        for reason in reasons:
            lines.append(f"- {reason}")
    else:
        lines.append("- **Status:** PASS")

    diff = {
        "passed": passed,
        "current_score": cur_score,
        "baseline_score": base_score,
        "delta": delta,
        "new_failures": [{"path": p, "rule": r} for p, r in new_failures],
        "reasons": reasons,
    }
    return passed, "\n".join(lines) + "\n", diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path, help="Current CLI JSON report")
    parser.add_argument(
        "--baseline", type=Path, help="Optional baseline CLI JSON report"
    )
    parser.add_argument(
        "--min-score", type=float, help="Fail if score is below threshold"
    )
    parser.add_argument(
        "--max-drop", type=float, help="Fail if score drops more than N points"
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON diff")
    args = parser.parse_args(argv)

    current = json.loads(args.current.read_text(encoding="utf-8"))
    baseline = (
        json.loads(args.baseline.read_text(encoding="utf-8"))
        if args.baseline and args.baseline.exists()
        else None
    )
    passed, markdown, diff = compare_reports(
        current, baseline, min_score=args.min_score, max_drop=args.max_drop
    )
    if args.json:
        print(json.dumps(diff, indent=2))
    else:
        print(markdown)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
