"""Extract typed discovery evidence from HTML without executing scripts."""

from collections import Counter
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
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
    dates: list[str] = Field(default_factory=list, exclude=True)
    advertised: list[str] = Field(default_factory=list, exclude=True)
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
        url = _resolve(base, node["href"])
        if not url:
            continue
        rel = {word.lower() for word in node.get("rel", [])}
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


def _text(tag: Tag) -> str:
    return tag.get_text(" ", strip=True)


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
    base = (_resolve(url, base_tag["href"]) if base_tag else None) or url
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
    labels = {label.get("for") for label in soup.select("label[for]") if _text(label)}
    unnamed = sum(
        not (
            node.get("aria-label")
            or node.get("aria-labelledby")
            or node.get("id") in labels
            or node.find_parent("label")
            or (node.name == "button" and _text(node))
            or (node.get("type") in {"submit", "button"} and node.get("value"))
        )
        for node in controls
    )
    scripts = soup.select('script:not([type="application/ld+json" i])')
    base_body = soup.body or soup
    passages = []
    for node in base_body.find_all(string=True):
        if len(passages) >= 300:
            break
        if (
            type(node) is not NavigableString
            # lxml may place a malformed document's main landmark inside head.
            or node.find_parent(["script", "style", "template", "noscript", "title"])
            or node.find_parent(hidden=True)
            or node.find_parent(attrs={"aria-hidden": "true"})
        ):
            continue
        value = " ".join(node.split())
        # Preserve the size bound without passing clipped text off as a full answer.
        if len(value) > 400:
            value = value[:399] + "…"
        if value:
            passages.append(value)
    return Page(
        passages=passages,
        advertised=_advertisements(soup, base),
        dates=[_text(tag) for tag in soup.select("time")],
        scripted=bool(scripts),
        scripts=[
            target for tag in scripts if (target := _resolve(base, tag.get("src")))
        ][:6],
        unnamed_controls=unnamed,
        control_count=len(controls),
        jsonld_blocks=len(soup.select('script[type="application/ld+json" i]')),
        url=url,
        title=_text(soup.title) if soup.title else None,
        description=description.get("content") if description else None,
        language=soup.html.get("lang") if soup.html else None,
        canonical_url=_resolve(base, canonical.get("href")) if canonical else None,
        headings=[
            Heading(level=int(tag.name[1]), text=_text(tag))
            for tag in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
        ],
        links=[
            Link(url=target, text=_text(tag))
            for tag in soup.find_all(["a", "area"], href=True)
            if (target := _resolve(base, tag["href"]))
        ],
        images=[
            Image(src=_resolve(base, tag.get("src")), alt=tag.get("alt"))
            for tag in soup.find_all("img")
        ],
        forms=[
            Form(
                action=_resolve(base, form["action"]) if form.get("action") else url,
                method=form.get("method", "get").upper(),
                # Never collect submitted values, including hidden fields.
                fields=[
                    field["name"]
                    for field in form.select("input[name],textarea[name],select[name]")
                ],
            )
            for form in soup.find_all("form")
        ],
        buttons=[
            tag.get("aria-label") or _text(tag) or tag.get("value", "")
            for tag in soup.select(
                'button, input[type="submit" i], input[type="button" i], [role="button"]'
            )
        ],
        semantic_elements=Counter(tag.name for tag in soup.find_all(_LANDMARKS)),
        structured_data=structured,
    )
