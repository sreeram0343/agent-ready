"""Reproducible classification and answer verification on frozen HTML cases."""

import json
from collections import Counter
from pathlib import Path

from agentready.analyzer.crawler import CrawlReport
from agentready.analyzer.parser import parse_html
from agentready.evaluation.readiness import evaluate as assess
from agentready.evaluation.retrieval import retrieve

SPLITS = ("development", "holdout", "challenge", "validation")


def _run(html: str, task: str) -> tuple[str, str | None, str | None]:
    """Run the production planner without labels before testing the supplied query."""
    page = parse_html(html.encode(), "https://benchmark.invalid/")
    result = assess(CrawlReport(pages=[page], attempted=1))
    planned = next(
        (trial.answer for trial in result.trials if trial.task == task), None
    )
    return result.classification, retrieve(task, [page]).answer, planned


def evaluate(split: str) -> dict:
    """Micro-average class decisions, counting abstentions as missed known labels."""
    if split not in SPLITS:
        raise ValueError("Unknown split")
    counts: Counter[str] = Counter()
    mistakes = []
    lines = (
        Path(__file__)
        .with_name(split + ".tsv")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    for i, row in enumerate(lines, 1):
        label, task, expected, html = row.split("\t")
        expected = None if expected == "-" else expected

        prediction, answer, planned = _run(html, task)
        counts["repeat"] += _run(html, task) == (prediction, answer, planned)
        counts["tp"] += prediction == label and label != "unknown"
        counts["fp"] += prediction != label and prediction != "unknown"
        counts["fn"] += prediction != label and label != "unknown"
        counts["answerable"] += expected is not None
        counts["correct"] += answer == expected and expected is not None
        counts["end_to_end"] += planned == expected and expected is not None
        counts["false_answers"] += answer is not None and answer != expected
        counts["false_planned"] += planned is not None and planned != expected
        counts["correct_abstentions"] += answer is None and expected is None
        if prediction != label or answer != expected or planned != expected:
            mistakes.append(i)
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        "split": split,
        "cases": len(lines),
        "true_positives": tp,
        "false_negatives": fn,
        "precision": tp / max(1, tp + fp),
        "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn),
        "false_positives": fp,
        "repeatability": counts["repeat"] / len(lines),
        "answer_accuracy": counts["correct"] / max(1, counts["answerable"]),
        "adaptive_task_accuracy": counts["end_to_end"] / max(1, counts["answerable"]),
        "answerable": counts["answerable"],
        "answers_correct": counts["correct"],
        "adaptive_correct": counts["end_to_end"],
        "adaptive_false_answers": counts["false_planned"],
        "false_answers": counts["false_answers"],
        "correct_abstentions": counts["correct_abstentions"],
        "review_rows": mistakes,
    }


if __name__ == "__main__":
    print(json.dumps([evaluate(split) for split in SPLITS], indent=2))
