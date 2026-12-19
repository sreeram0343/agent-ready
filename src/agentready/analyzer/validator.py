"""Offline validation and normalization of website scan targets."""

import re
from ipaddress import IPv4Address, IPv6Address
from unicodedata import normalize
from urllib.parse import quote, urlsplit

from agentready.core.exceptions import InvalidURLError

_DEFAULT_PORTS = {"http": 80, "https": 443}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_ESCAPE = re.compile(r"%(?![a-fA-F0-9]{2})")
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"


def _normalize_host(host: str, bracketed: bool) -> str:
    """Canonicalize IP literals or validate individual DNS labels."""
    if "%" in host:
        raise InvalidURLError(
            "Encoded hosts and IPv6 zone identifiers are unsupported."
        )
    if bracketed:
        return f"[{IPv6Address(host).compressed}]"

    original = normalize("NFC", host.removesuffix("."))
    name = original.encode("idna").decode("ascii").lower()
    labels = name.split(".")
    if len(name) > 253 or not all(_LABEL.fullmatch(label) for label in labels):
        raise InvalidURLError("Invalid hostname.")
    # Refuse lossy IDNA mappings such as converting "ß" to "ss".
    for source, label in zip(original.split("."), labels, strict=True):
        decoded = label.encode("ascii").decode("idna")
        if not source.isascii() and decoded != source:
            raise InvalidURLError("Ambiguous international hostname.")

    # Reject abbreviated, octal and hexadecimal forms that clients parse differently.
    if re.fullmatch(r"[0-9]+|0x[0-9a-f]*", labels[-1]):
        return str(IPv4Address(name))
    return name


def validate_url(url: str) -> str:
    """Return a normalized absolute HTTP(S) URL or raise InvalidURLError.

    Only syntax is checked. The fetcher must enforce destination policy on
    every connection and redirect, including after DNS resolution.
    """
    if not isinstance(url, str) or not url.strip():
        raise InvalidURLError("A non-empty URL string is required.")
    # urlsplit silently removes certain control characters before parsing.
    url = url.strip(" ")
    if "\\" in url or any(c.isspace() or not c.isprintable() for c in url):
        raise InvalidURLError("Unexpected whitespace, control character or backslash.")
    if _BAD_ESCAPE.search(url):
        raise InvalidURLError("Invalid percent escape.")

    try:
        parts = urlsplit(url)
        if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
            raise InvalidURLError("An absolute HTTP or HTTPS URL is required.")
        if "@" in parts.netloc:
            raise InvalidURLError("URL credentials are unsupported.")

        bracketed = parts.netloc.startswith("[")
        if "[" in parts.netloc and not re.fullmatch(
            r"\[[^\]]+\](?::[0-9]+)?", parts.netloc
        ):
            raise InvalidURLError("Invalid IPv6 authority.")
        if parts.netloc.endswith(":") or parts.port == 0:
            raise InvalidURLError("Expected a port between 1 and 65535.")

        host = _normalize_host(parts.hostname, bracketed)
        if parts.port is not None and parts.port != _DEFAULT_PORTS[parts.scheme]:
            host += f":{parts.port}"

        # Keep existing escapes, duplicate query keys and an explicit empty query.
        path = quote(parts.path or "/", safe=_PATH_SAFE)
        query = ""
        if "?" in url.partition("#")[0]:
            query = "?" + quote(parts.query, safe=_PATH_SAFE + "?")
        return f"{parts.scheme}://{host}{path}{query}"
    except ValueError:
        # Parser errors can include sensitive portions of the original input.
        raise InvalidURLError("Invalid URL host, port or encoding.") from None
