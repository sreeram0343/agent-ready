"""Extract typed discovery evidence from HTML without executing scripts."""

from collections import Counter
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag
from bs4.exceptions import ParserRejectedMarkup
from pydantic import BaseModel, JsonValue, TypeAdapter, ValidationError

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


def _resolve(base: str, value: str | None) -> str | None:
    """Skip unsupported or malformed individual references."""
    if value is None:
        return None
    try:
        return validate_url(urljoin(base, value.strip()))
    except (InvalidURLError, ValueError):
        return None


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

    return Page(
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
