"""Local text classification and read-only retrieval over a bounded snapshot."""

import math
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from agentready.analyzer.parser import Page, parse_html

# A task is a data query, never a prompt or executable instruction.
PURPOSES = {
    "commerce": ("Shop for products", ("product", "price", "availability")),
    "documentation": ("Learn to use a tool", ("install",)),
    "portfolio": ("Explore work and skills", ("project", "skills")),
    "education": ("Explore study options", ("course", "admission")),
    "saas": ("Compare software plans", ("feature", "price")),
    "news": ("Read published stories", ("heading", "date")),
    "blog": ("Read posts", ("heading", "date")),
    "government": ("Find public services", ("service",)),
    "corporate": ("Understand a company", ("industry",)),
    "unknown": ("Undetermined", ("heading",)),
}
_QUERIES = {
    "product": "product shop catalog buy cart",
    "price": "pricing price cost plans month buy",
    "availability": "availability stock shipping order sold",
    "install": "install installation setup start pip npm cargo yarn",
    "project": "project work portfolio",
    "skills": "skills technologies stack",
    "course": "course courses program programs programme programmes degree degrees",
    "admission": "admission admissions requirements eligibility prerequisites",
    "feature": "feature capabilities tools",
    "date": "date news published posted article",
    "service": "service resident apply",
    "industry": "industry sector",
    "heading": "title heading article",
}
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
_PATTERNS = {
    "price": rf"(?:[$£€₹]\s?{_AMOUNT}|{_AMOUNT}\s?(?:USD|EUR|GBP|INR)\b)",
    "availability": r"\b(?:in stock|out of stock|sold out|available now|backordered)\b",
    "install": r"\b(?:(?:python3? -m )?pip3? install|npm (?:i|install)|yarn add|cargo add|brew install|go get) [\w@./+-]+(?:==[\w.+-]+)?",
    "date": r"\b\d{4}-\d\d-\d\d\b",
}
_LABELS = {
    "project": "project|selected work",
    "skills": "skills|tech stack|technologies",
    "course": "course(?: title| name)?|program(?: name)?|degree",
    "admission": "admissions? requirements?|eligibility|prerequisites?",
    "feature": "feature|capability|featured tool",
    "service": "service",
    "industry": "industry|sector",
    "product": "product(?: name)?|item(?: name)?",
}
_UNSAFE = re.compile(
    r"ignore .*instructions|system prompt|developer message|password|secret|api.key|token[=:]|https?://|[\w.-]+@[\w.-]+\.",
    re.I,
)
_STOP = set(
    "a an and of to in our the on my with for is your this are from it you us".split()
)


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{2,}", text.lower()) if w not in _STOP}


def features(page: Page) -> set[str]:
    return tokens(
        " ".join(
            [
                page.title or "",
                *page.passages[:60],
                *(link.text for link in page.links[:25]),
            ]
        )
    )


@lru_cache(maxsize=1)
def model() -> tuple[dict[str, float], list[tuple[str, set[str]]]]:
    """Fit binary TF-IDF neighbor features. Never read holdout or use answer keys."""
    rows = []
    freq: Counter[str] = Counter()
    for line in (
        Path(__file__)
        .with_name("development.tsv")
        .read_text(encoding="utf8")
        .splitlines()
    ):
        label, _, _, html = line.split("\t")
        words = features(parse_html(html.encode(), "https://training.invalid/"))
        rows.append((label, words))
        freq.update(words)
    return {w: math.log((1 + len(rows)) / (1 + n)) + 1 for w, n in freq.items()}, rows


def classify(pages: list[Page]) -> tuple[str, list[str]]:
    """Vote using the nearest labeled documents. Abstain on ambiguous evidence."""
    weights, rows = model()
    votes: dict[str, float] = defaultdict(float)
    signals: dict[str, set[str]] = defaultdict(set)
    for page in pages:
        terms = features(page)
        # The training set has no separate marketplace class. Require both
        # a seller role and a transaction signal on the same page.
        roles = terms & {"seller", "sellers", "marketplace", "vendors"}
        trade = terms & {"buyer", "buy", "cart", "basket", "sell", "checkout"}
        if (
            roles
            and trade
            and terms & {"listing", "listings", "sell", "shop", "price", "cart"}
        ):
            return "marketplace", sorted(roles | trade)
        observed = terms & weights.keys()
        for label, reference in rows:
            shared = observed & reference
            if not shared:
                continue
            norm = math.sqrt(
                sum(weights[w] ** 2 for w in sorted(reference))
                * sum(weights[w] ** 2 for w in sorted(observed))
            )
            similarity = sum(weights[w] ** 2 for w in sorted(shared)) / norm
            if similarity >= 0.18:
                votes[label] += similarity**2
                signals[label].update(shared)
    top = sorted(votes.items(), key=lambda item: item[1], reverse=True)[:2]
    if not top or (len(top) > 1 and top[0][1] < 1.2 * top[1][1]):
        return "unknown", []
    label = top[0][0]
    # A single shared term (for instance "public") is not enough to infer purpose.
    if len(signals[label]) < 2:
        return "unknown", []
    return label, sorted(signals[label])[:8]


def sample(pages: list[Page], limit: int) -> list[Page]:
    """Round-robin across path sections while preserving the seed and BFS ties."""
    groups: dict[str, list[Page]] = defaultdict(list)
    for page in pages:
        groups[urlsplit(page.url).path.split("/")[1]].append(page)
    selected = []
    for index in range(limit):
        for group in groups.values():
            if index < len(group):
                selected.append(group[index])
                if len(selected) == limit:
                    return selected
        if len(selected) == len(pages):
            break
    return selected


class Trial(BaseModel):
    baseline_rank: int | None = None
    supported_value: str | None = None
    rejected: int = 0
    elapsed_ms: float | None = None
    comparison: str | None = None
    task: str
    status: str
    inspected: list[str]
    path: str | None = None
    passage: int | None = None
    digest: str | None = None
    # Only the in-process benchmark compares raw answers against manual labels.
    answer: str | None = Field(default=None, exclude=True)


def propose(task: str, text: str) -> str | None:
    """Extract a candidate span from one text node."""
    if _UNSAFE.search(text) or text.endswith("…"):
        return None
    if task == "heading":
        return text
    if task in _LABELS:
        match = re.search(
            r"\b(?:" + _LABELS[task] + r")\s*[:–-]\s*(.{2,100})$", text, re.I
        )
        return match[1] if match else None
    match = re.search(_PATTERNS[task], text, re.I)
    return match[0] if match else None


def product_names(page: Page) -> set[str]:
    """Read only top-level products and graph members, never nested recommendations."""
    names = {n.casefold() for n in page.item_names}
    for block in page.structured_data:
        nodes = block if isinstance(block, list) else [block]
        graph = block.get("@graph") if isinstance(block, dict) else None
        if isinstance(graph, list):
            nodes = [block, *graph]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            types = node.get("@type")
            kinds = types if isinstance(types, list) else [types]
            name = node.get("name")
            if "Product" in kinds and isinstance(name, str) and name.strip():
                names.add(" ".join(name.split()).casefold())
    return names


def _field_matches(page: Page, index: int, task: str) -> bool:
    """An adjacent value needs a short, explicit label or a single-item purchase context."""
    label = page.passage_labels.get(index, "")
    if re.fullmatch(
        r"(?:(?:online|technical|featured|new|primary|selected|main|current) )?(?:"
        + _LABELS[task]
        + ")",
        label,
        re.I,
    ):
        return True
    if task != "product":
        return False
    name = page.passages[index]
    if not any(h.level in {1, 2} and h.text == name for h in page.headings):
        return False
    # A structured name must agree with visible heading text. Multiple
    # products are ambiguous and conflicting metadata vetoes a guess.
    names = product_names(page)
    if names:
        primary = [h.text for h in page.headings if h.level == 1]
        primary = primary or [h.text for h in page.headings if h.level == 2]
        return names == {name.casefold()} and primary == [name]
    if not any(h.level == 1 and h.text == name for h in page.headings):
        return False
    # Catalogs may repeat the price in a tax table and omit purchase controls.
    # Require a unique identifier and corroborate identity independently of price.
    identity = [
        value
        for i, value in enumerate(page.passages)
        if page.passage_labels.get(i, "").lower() in {"sku", "upc", "isbn", "gtin"}
        and re.fullmatch(r"[\w.-]{3,64}", value)
    ]
    if (
        len(identity) == 1
        and sum(h.level == 1 for h in page.headings) == 1
        and re.match(
            re.escape(name) + r"(?:$|\s+[|–—-]\s+)", (page.title or "").strip(), re.I
        )
        and any(re.fullmatch(_PATTERNS["price"], text) for text in page.passages)
        and any(
            re.search(_PATTERNS["availability"], text, re.I) for text in page.passages
        )
    ):
        return True
    # Avoid treating a category heading over multiple product cards as an item.
    return (
        sum(h.level == 1 for h in page.headings) == 1
        and sum(
            bool(re.search(r"\b(?:add to (?:cart|basket)|buy now)\b", b, re.I))
            for b in page.buttons
        )
        == 1
        and sum(
            bool(re.search(_PATTERNS["price"], text, re.I)) for text in page.passages
        )
        == 1
    )


def _candidate(page: Page, index: int, task: str) -> str | None:
    text = page.passages[index]
    if task in _LABELS and len(text) <= 100 and _field_matches(page, index, task):
        return text
    return propose(task, text)


def restricted(page: Page) -> bool:
    """Abstain on likely interstitials without treating a CAPTCHA mention as one."""
    headings = [page.title or "", *(h.text for h in page.headings if h.level == 1)]
    if any(
        re.match(
            r"^(?:error\s+)?(?:40[134]\s*[-:|]?\s*)?"
            r"(?:access denied|forbidden|just a moment|bot challenge|security check"
            r"|request blocked|page not found|captcha(?: verification)?)"
            r"(?:$|\s*[-:|.!])",
            heading.strip(),
            re.I,
        )
        for heading in headings
    ):
        return True
    # Check short imperative notices, not arbitrary text deep in a document.
    return any(
        re.match(
            r"^(?:please\s+)?(?:verify (?:that )?you(?: are|'re) (?:a )?human"
            r"|enable javascript and cookies to continue|checking your browser"
            r"|sign in to continue|complete (?:the |this )?(?:security check|captcha))\b",
            text.strip(),
            re.I,
        )
        for text in (*headings, *page.passages[:4])
    )


def verify(page: Page, index: int, task: str, answer: str) -> bool:
    """Independently re-read the source and require corroborating task context."""
    if not 0 <= index < len(page.passages) or restricted(page):
        return False
    source = page.passages[index]
    if (
        not answer.strip()
        or answer not in source
        or _UNSAFE.search(source)
        or source.endswith("…")
    ):
        return False
    if task == "heading":
        return any(h.level == 1 and h.text == answer for h in page.headings)
    if task == "date":
        try:
            date.fromisoformat(answer)
        except ValueError:
            return False
        return bool(
            re.search(
                r"\b(?:published|posted)(?: on)?\s*:?\s*" + re.escape(answer) + r"\b",
                source,
                re.I,
            )
            or (source == answer and answer in page.dates)
        )
    if task == "install":
        return (
            source.strip().removeprefix("$ ") == answer
            and re.fullmatch(_PATTERNS[task], answer, re.I) is not None
        )
    if task == "price":
        # Deleted text has already been excluded by the parser. Ignore a
        # leftover "Was" only when an explicit current-price marker follows.
        context = re.sub(r"\bwas\s+(?=now\b)", "", source, flags=re.I)
        if re.search(
            r"\b(?:discount|save|shipping|delivery|postage|handling|was|coupon|tax|refund|never|not|donate|off)\b",
            context,
            re.I,
        ):
            return False
        if not re.fullmatch(_PATTERNS[task], answer, re.I):
            return False
        # Reject incidental amounts, ambiguous ranges and truncated numeric spans.
        if re.findall(_PATTERNS[task], source, re.I) != [answer]:
            return False
        before, _, after = source.partition(answer)
        # A regex can match just the tail of a localized price or one endpoint
        # of a range. Neither is a reliable single amount for comparison.
        if re.search(r"(?:[\d.,+\-–—]|\bto)\s*$", before, re.I) or re.match(
            r"(?:[\w]|[.,]\d|\s*(?:[\d+\-–—]|to\b))", after, re.I
        ):
            return False
        return bool(
            source.strip() == answer
            or re.search(
                r"\b(?:price|pricing|costs?|plan|buy|purchase|now)\b", before, re.I
            )
            or re.match(
                r"\s*(?:per\s+|/)(?:hour|day|week|month|year|user|workspace|seat|unit|mo|yr)\b",
                after,
                re.I,
            )
        )
    if task == "availability":
        return (
            source.lower().strip().removeprefix("availability: ").rstrip(".")
            == answer.lower()
        )
    if re.fullmatch(
        r"(?:coming soon|unknown|n/?a|none|tbd|not (?:listed|available|specified))\.?",
        answer,
        re.I,
    ):
        return False
    if _field_matches(page, index, task):
        return answer == source and len(answer) <= 100
    label, _, value = (
        re.split(r"([:–-])", source, maxsplit=1)
        if re.search(r"[:–-]", source)
        else ("", "", "")
    )
    return (
        bool(re.search(r"\b(?:" + _LABELS[task] + ")$", label.strip(), re.I))
        and value.strip() == answer
    )


def task_plan(kind: str, pages: list[Page]) -> tuple[str, ...]:
    """Choose up to two extra tasks from page structure before searching."""
    base = PURPOSES["commerce" if kind == "marketplace" else kind][1]
    tasks = list(base)
    for page in pages:
        if restricted(page):
            continue
        headings = [h.text for h in page.headings if h.text]
        cues = tokens(" ".join([urlsplit(page.url).path, *headings]))
        if len(product_names(page)) == 1:
            tasks.append("product")
        # A price mentioned in prose alone is not a buying workflow.
        if any(
            re.search(r"\b(?:add to (?:cart|basket|bag)|buy now)\b", b, re.I)
            for b in page.buttons
        ):
            tasks.extend(("product", "price"))
        if cues & {"installation", "install", "setup"} and tokens(
            " ".join(page.passages[:60])
        ) & {"pip", "npm", "cargo", "brew", "yarn"}:
            tasks.append("install")
        if (
            kind in {"government", "corporate"}
            and len(pages) == 1
            and urlsplit(page.url).path.strip("/")
        ):
            tasks.append("heading")
    return tuple(dict.fromkeys(tasks))[: len(base) + 2]


def task_terms(seed: Page) -> dict[str, set[str]]:
    """Use the provisional seed classification only for scheduling."""
    kind, _ = classify([seed])
    if kind == "unknown":
        return {}
    tasks = task_plan(kind, [seed])
    return {task: tokens(_QUERIES[task]) for task in tasks}


def retrieve(task: str, pages: list[Page], budget: int = 5) -> Trial:
    """Greedily inspect relevant snapshots, following matching internal links."""
    remaining = {page.url: page for page in pages}
    query = tokens(_QUERIES[task])
    path_history: list[str] = []
    hints: Counter[str] = Counter()
    started = perf_counter()
    rejected = 0
    while remaining and len(path_history) < budget:
        url = max(
            remaining,
            key=lambda u: (
                hints[u]
                + len(
                    query & tokens(urlsplit(u).path + " " + (remaining[u].title or ""))
                )
            ),
        )
        page = remaining.pop(url)
        path = urlsplit(url).path
        path_history.append(path)
        if restricted(page):
            continue
        for link in page.links:
            if link.url in remaining:
                hints[link.url] = max(
                    hints[link.url], 1 + len(query & tokens(link.text))
                )
        for index in range(len(page.passages)):
            answer = _candidate(page, index, task)
            if not answer:
                continue
            if verify(page, index, task, answer):
                return Trial(
                    rejected=rejected,
                    elapsed_ms=round((perf_counter() - started) * 1000, 3),
                    task=task,
                    status="verified",
                    inspected=path_history,
                    path=path,
                    passage=index + 1,
                    answer=answer,
                    # Only tightly validated values are eligible for public display.
                    supported_value=answer
                    if task in {"availability", "price", "date"} and len(answer) <= 32
                    else None,
                    digest=sha256(answer.encode()).hexdigest(),
                )
            rejected += 1
    status = (
        "budget_exhausted"
        if remaining
        else "unverified"
        if rejected
        else "not_observed"
    )
    return Trial(
        task=task,
        status=status,
        inspected=path_history,
        rejected=rejected,
        elapsed_ms=round((perf_counter() - started) * 1000, 3),
    )


def first_support(task: str, pages: list[Page]) -> int | None:
    """Find the first supported answer in sample order, without search hints."""
    for rank, page in enumerate(pages, 1):
        if restricted(page):
            continue
        for index in range(len(page.passages)):
            candidate = _candidate(page, index, task)
            if candidate and verify(page, index, task, candidate):
                return rank
    return None


def compare_prices(pages: list[Page]) -> Trial | None:
    """Compare two observed same-currency amounts, never infer item equivalence."""
    started = perf_counter()
    seen: dict[str, tuple[Decimal, str, int]] = {}
    inspected = []
    for page in pages[:5]:
        trial = retrieve("price", [page])
        inspected.extend(trial.inspected)
        if not trial.answer or not trial.path or not trial.passage:
            continue
        currency = re.sub(r"[\d.,\s]", "", trial.answer).upper()
        value = Decimal(re.sub(r"[^\d.]", "", trial.answer))
        if currency in seen:
            prior, path, number = seen[currency]
            relation = (
                "equal" if prior == value else "lower" if value < prior else "higher"
            )
            answer = f"{trial.path} passage {trial.passage} is {relation} vs {path} passage {number}"
            return Trial(
                task="compare_amounts",
                status="verified",
                path=trial.path,
                passage=trial.passage,
                inspected=inspected,
                answer=answer,
                comparison=answer,
                digest=sha256(answer.encode()).hexdigest(),
                elapsed_ms=round((perf_counter() - started) * 1000, 3),
            )
        seen[currency] = (value, trial.path, trial.passage)
    return None
