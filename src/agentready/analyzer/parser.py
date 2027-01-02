"""Extract typed discovery evidence from HTML without executing scripts."""

import re
from collections import Counter
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString
from bs4.exceptions import ParserRejectedMarkup
from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import HTMLParsingError, InvalidURLError

_JSON = TypeAdapter(JsonValue)
_LANDMARKS = (
    "header",
    "nav",
    "main",
    "section",
    "article",
    "aside",
    "footer",
    "figure",
    "address",
    "details",
)


class Heading(BaseModel):
    level: int
    text: str


class Link(BaseModel):
    url: str
    text: str


class Image(BaseModel):
    src: str | None
    # An empty alt marks a decorative image, while a missing alt is unknown.
    alt: str | None


class Form(BaseModel):
    action: str | None
    method: str
    fields: list[str]


class Page(BaseModel):
    """Evidence for one final response URL, in document order."""

    url: str
    title: str | None
    description: str | None
    language: str | None
    canonical_url: str | None
    headings: list[Heading]
    links: list[Link]
    images: list[Image]
    forms: list[Form]
    buttons: list[str]
    semantic_elements: dict[str, int]
    structured_data: list[JsonValue]
    # Transient retrieval context must not leak into reports or stored snapshots.
    passages: list[str] = Field(default_factory=list, exclude=True)
    passage_labels: dict[int, str] = Field(default_factory=dict, exclude=True)
    dates: list[str] = Field(default_factory=list, exclude=True)
    advertised: list[str] = Field(default_factory=list, exclude=True)
    item_names: list[str] = Field(default_factory=list, exclude=True)
    product_links: set[str] = Field(default_factory=set, exclude=True)
    stylesheets: list[str] = Field(default_factory=list, exclude=True)
    scripts: list[str] = Field(default_factory=list, exclude=True)
    scripted: bool = False
    static_chars: int | None = None
    unnamed_controls: int = 0
    control_count: int = 0
    jsonld_blocks: int = 0


def _resolve(base: str, value: str | None) -> str | None:
    """Skip unsupported or malformed individual references."""
    if value is None:
        return None
    try:
        return validate_url(urljoin(base, value.strip()))
    except (InvalidURLError, ValueError):
        return None


def _advertisements(soup: BeautifulSoup, base: str) -> list[str]:
    """Classify link relations and complete path segments without contacting endpoints."""
    found = set()
    for node in soup.select("link[href],a[href]"):
        url = _resolve(base, _attr(node, "href"))
        if not url:
            continue
        rel_val = node.get("rel")
        rel_tokens = (
            rel_val if isinstance(rel_val, list) else [rel_val] if rel_val else []
        )
        rel = {str(word).lower() for word in rel_tokens}
        segments = set(urlsplit(url).path.lower().split("/"))
        if rel & {"service-desc", "service-doc", "api"} or segments & {
            "api",
            "openapi",
            "openapi.json",
            "openapi.yaml",
            "swagger.json",
            "api-docs",
        }:
            found.add("api")
        if "mcp" in rel or "mcp" in segments:
            found.add("mcp")
    return sorted(found)


def _attr(tag: Tag, name: str) -> str | None:
    """Return a tag attribute as a plain string, ignoring list-valued tokens."""
    value = tag.get(name)
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    return None


def _text(tag: Tag) -> str:
    return tag.get_text(" ", strip=True)


def _passages(body: Tag) -> tuple[list[str], dict[int, str]]:
    """Keep inline emphasis together and preserve explicit HTML label relationships."""
    groups: list[tuple[Tag | None, str]] = []
    join = {"h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "th", "td", "p", "pre"}
    join.update({"li", "summary"})
    for node in body.find_all(string=True):
        if type(node) is not NavigableString or not node.strip():
            continue
        block = None
        for parent in node.parents:
            if (
                parent.name
                in {
                    "script",
                    "style",
                    "template",
                    "noscript",
                    "title",
                    "s",
                    "strike",
                    "del",
                }
                or parent.has_attr("hidden")
                or parent.get("aria-hidden") == "true"
            ):
                break
            if block is None and parent.name in join:
                block = parent
        else:
            if block is None and node.parent and node.parent.name == "a":
                block = node.parent
            # Loop completion means no ancestor hid or invalidated the text.
            value = " ".join(node.split())
            if block is not None and groups and groups[-1][0] is block:
                value = groups.pop()[1] + " " + value
            elif len(groups) == 300:
                break
            groups.append((block, value if len(value) <= 400 else value[:399] + "…"))

    labels: dict[int, str] = {}
    for index, (tag, _) in enumerate(groups):
        if not index or tag is None:
            continue
        previous, label = groups[index - 1]
        if previous is None or len(label) > 60:
            continue
        # Accept a direct heading or the first item in an adjacent container.
        container = tag
        if (
            tag.name in {"li", "summary"}
            and tag.parent
            and tag.parent.name in {"ul", "ol", "details"}
        ):
            if tag.find_previous_sibling() is not None:
                continue
            container = tag.parent
        if container.find_previous_sibling() is not previous:
            continue
        if previous.name in {"h2", "h3", "h4"} and tag.name in {"a", "li", "summary"}:
            labels[index] = label.rstrip(":")
            continue
        pair = (previous.name, tag.name)
        if pair in {("dt", "dd"), ("th", "td")} or (
            "p" in pair and any(name in {"h2", "h3", "h4"} for name in pair)
        ):
            labels[index] = label.rstrip(":")
    return [value for _, value in groups], labels


def _product_links(soup: BeautifulSoup, base: str) -> set[str]:
    """Prefer a card's detail heading over its image, category and cart links."""
    targets = set()
    for heading in soup.select("h2 a[href], h3 a[href], h4 a[href]", limit=300):
        card = heading.find_parent(["article", "li"])
        if not card or not re.search(
            r"[$£€₹]\s*\d|\d\s*(?:USD|EUR|GBP|INR)\b", _text(card)[:1500]
        ):
            continue
        target = _resolve(base, _attr(heading, "href"))
        if target and (_text(heading) or _attr(heading, "title")):
            targets.add(target)
    return targets


def parse_html(body: bytes, url: str, charset: str | None = None) -> Page:
    """Recover imperfect HTML with lxml and resolve links against the first base."""
    url = validate_url(url)
    try:
        # libxml2 builds differ in which HTTP charset aliases they recognize.
        # Decode explicit text encodings with Python and let lxml detect the rest.
        markup: bytes | str = body
        if charset:
            try:
                markup = body.decode(charset, errors="replace")
            except LookupError:
                pass
        soup = BeautifulSoup(markup, "lxml")
    except (ParserRejectedMarkup, ValueError, LookupError, RecursionError):
        raise HTMLParsingError("Unable to parse HTML.") from None

    base_tag = soup.find("base", href=True)
    base = (
        _resolve(url, _attr(base_tag, "href")) if isinstance(base_tag, Tag) else None
    ) or url
    description = soup.select_one('meta[name="description" i]')
    canonical = soup.select_one('link[rel~="canonical" i]')
    structured: list[JsonValue] = []
    for script in soup.select('script[type="application/ld+json" i]'):
        try:
            structured.append(_JSON.validate_json(script.string or ""))
        except ValidationError:
            # A broken JSON-LD block should not discard the rest of the page.
            continue

    controls = soup.select('button, input:not([type="hidden"]), select, textarea')
    labels = {
        _attr(label, "for") for label in soup.select("label[for]") if _text(label)
    }
    unnamed = sum(
        not (
            _attr(node, "aria-label")
            or _attr(node, "aria-labelledby")
            or _attr(node, "id") in labels
            or node.find_parent("label")
            or (node.name == "button" and _text(node))
            or (_attr(node, "type") in {"submit", "button"} and _attr(node, "value"))
        )
        for node in controls
    )
    scripts = soup.select('script:not([type="application/ld+json" i])')
    passages, passage_labels = _passages(soup.body or soup)
    return Page(
        item_names=[
            _text(tag)
            for tag in soup.select('[itemprop~="name"]')
            if (scope := tag.find_parent(attrs={"itemscope": True})) is not None
            and _attr(scope, "itemtype")
            in {"https://schema.org/Product", "http://schema.org/Product"}
            and _text(tag)
        ],
        product_links=_product_links(soup, base),
        passages=passages,
        passage_labels=passage_labels,
        advertised=_advertisements(soup, base),
        dates=[_text(tag) for tag in soup.select("time")],
        scripted=bool(scripts),
        stylesheets=list(
            dict.fromkeys(
                target
                for tag in soup.select('link[rel~="stylesheet" i][href]', limit=16)
                if (target := _resolve(base, _attr(tag, "href")))
            )
        ),
        scripts=[
            target for tag in scripts if (target := _resolve(base, _attr(tag, "src")))
        ][:6],
        unnamed_controls=unnamed,
        control_count=len(controls),
        jsonld_blocks=len(soup.select('script[type="application/ld+json" i]')),
        url=url,
        title=_text(soup.title) if soup.title else None,
        description=_attr(description, "content") if description else None,
        language=_attr(soup.html, "lang") if soup.html else None,
        canonical_url=_resolve(base, _attr(canonical, "href")) if canonical else None,
        headings=[
            # Preserve adjacent inline text as Chromium does. Adding a space
            # before a permalink changes an exact accessible-name match.
            Heading(level=int(tag.name[1]), text=" ".join(tag.get_text().split()))
            for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
        ],
        links=[
            Link(
                url=target, text=(_attr(tag, "aria-label") or "").strip() or _text(tag)
            )
            for tag in soup.find_all(["a", "area"], href=True)
            if (target := _resolve(base, _attr(tag, "href")))
        ],
        images=[
            Image(src=_resolve(base, _attr(tag, "src")), alt=_attr(tag, "alt"))
            for tag in soup.find_all("img")
        ],
        forms=[
            Form(
                action=_resolve(base, _attr(form, "action"))
                if _attr(form, "action")
                else url,
                method=(_attr(form, "method") or "get").upper(),
                # Never collect submitted values, including hidden fields.
                fields=[
                    name
                    for field in form.select("input[name],textarea[name],select[name]")
                    if (name := _attr(field, "name")) is not None
                ],
            )
            for form in soup.find_all("form")
        ],
        buttons=[
            _attr(tag, "aria-label") or _text(tag) or (_attr(tag, "value") or "")
            for tag in soup.select(
                'button, input[type="submit" i], input[type="button" i], [role="button"]'
            )
        ],
        semantic_elements=Counter(tag.name for tag in soup.find_all(_LANDMARKS)),
        structured_data=structured,
    )
