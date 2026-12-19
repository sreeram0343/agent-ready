"""Versioned, deterministic checks on parsed evidence from one page."""

from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, computed_field

from agentready.analyzer.parser import Page

Category = Literal["discoverability", "semantics"]


class Finding(BaseModel, frozen=True):
    """An observed count and a deterministic recommendation for a failed check."""

    rule: str
    category: Category
    passed: bool
    evidence: str
    recommendation: str | None


class Scorecard(BaseModel, frozen=True):
    """Each applicable check has equal weight within its category."""

    version: Literal["1.0"] = "1.0"
    findings: tuple[Finding, ...]

    def _percent(self, category: Category) -> float:
        checks = [f.passed for f in self.findings if f.category == category]
        return round(100 * sum(checks) / len(checks), 2)

    @computed_field
    @property
    def discoverability(self) -> float:
        return self._percent("discoverability")

    @computed_field
    @property
    def semantics(self) -> float:
        return self._percent("semantics")

    @computed_field
    @property
    def overall(self) -> float:
        return round((self.discoverability + self.semantics) / 2, 2)


def score_page(page: Page) -> Scorecard:
    """Use aggregate observations so findings never copy page content or URLs."""
    findings: list[Finding] = []

    def check(
        category: Category, rule: str, passed: bool, evidence: str, fix: str
    ) -> None:
        findings.append(
            Finding(
                category=category,
                rule=rule,
                passed=passed,
                evidence=evidence,
                recommendation=None if passed else fix,
            )
        )

    for rule, value, fix in (
        ("title", page.title, "Give the page a descriptive title."),
        ("description", page.description, "Add a concise meta description."),
        ("canonical", page.canonical_url, "Declare a valid canonical URL."),
    ):
        present = bool(value and value.strip())
        check(
            "discoverability",
            rule,
            present,
            "present" if present else "missing or blank",
            fix,
        )
    links = sum(bool(link.text.strip()) for link in page.links)
    check(
        "discoverability",
        "links",
        links > 0,
        f"{links} text links",
        "Provide a crawlable link with descriptive text.",
    )

    main = page.semantic_elements.get("main", 0)
    check(
        "semantics",
        "main",
        main == 1,
        f"{main} main elements",
        "Use one main landmark.",
    )
    h1 = sum(h.level == 1 and bool(h.text.strip()) for h in page.headings)
    check(
        "semantics",
        "h1",
        h1 == 1,
        f"{h1} nonempty H1 headings",
        "Provide one descriptive H1.",
    )
    language = bool((page.language or "").strip())
    check(
        "semantics",
        "language",
        language,
        "declared" if language else "missing",
        "Set the HTML lang attribute.",
    )
    # Omit checks with no applicable elements instead of awarding free points.
    if len(page.headings) > 1:
        jumps = sum(b.level > a.level + 1 for a, b in pairwise(page.headings))
        check(
            "semantics",
            "heading_order",
            not jumps,
            f"{jumps} skipped heading levels",
            "Nest headings without skipping levels.",
        )
    if page.images:
        missing = sum(image.alt is None for image in page.images)
        check(
            "semantics",
            "alt",
            not missing,
            f"{missing} of {len(page.images)} images missing alt",
            "Add alt text or use empty alt for decorative images.",
        )
    return Scorecard(findings=tuple(findings))
