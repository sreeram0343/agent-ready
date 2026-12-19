"""Reproducible classification and answer verification on frozen HTML cases."""

import json
from collections import Counter
from pathlib import Path

from agentready.analyzer.parser import parse_html
from agentready.evaluation.retrieval import PURPOSES, classify, retrieve


def evaluate(split: str) -> dict:
    """Micro-average class decisions, counting abstentions as missed known labels."""
    if split not in {"development", "holdout"}:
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

        def run(html=html, task=task):
            page = parse_html(html.encode(), "https://benchmark.invalid/")
            predicted, _ = classify([page])
            return predicted, retrieve(task, [page]).answer

        prediction, answer = run()
        counts["repeat"] += run() == (prediction, answer)
        counts["tp"] += prediction == label and label != "unknown"
        counts["fp"] += prediction != label and prediction != "unknown"
        counts["fn"] += prediction != label and label != "unknown"
        counts["answerable"] += expected is not None
        counts["correct"] += answer == expected and expected is not None
        counts["end_to_end"] += (
            answer == expected
            and expected is not None
            and task in PURPOSES[prediction][1]
        )
        counts["false_answers"] += answer is not None and answer != expected
        counts["correct_abstentions"] += answer is None and expected is None
        if prediction != label or answer != expected:
            mistakes.append(i)
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        "split": split,
        "cases": len(lines),
        "precision": tp / max(1, tp + fp),
        "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn),
        "false_positives": fp,
        "repeatability": counts["repeat"] / len(lines),
        "answer_accuracy": counts["correct"] / max(1, counts["answerable"]),
        "adaptive_task_accuracy": counts["end_to_end"] / max(1, counts["answerable"]),
        "answerable": counts["answerable"],
        "false_answers": counts["false_answers"],
        "correct_abstentions": counts["correct_abstentions"],
        "review_rows": mistakes,
    }


if __name__ == "__main__":
    print(
        json.dumps([evaluate(split) for split in ("development", "holdout")], indent=2)
    )
