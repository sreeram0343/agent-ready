"""Bounded HTTP requests for public websites."""

import asyncio
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address, ip_network
from types import TracebackType
from urllib.parse import urljoin

import httpx

from agentready.analyzer.validator import validate_url
from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import (
    InvalidURLError,
    WebsiteFetchError,
    WebsiteTimeoutError,
)
from agentready.core.logger import get_logger

logger = get_logger(__name__)
USER_AGENT = "AgentReady"
RequestPolicy = Callable[[str], Awaitable[bool]]
_HTML = {"text/html", "application/xhtml+xml"}
_XML = {"application/xml", "text/xml", "application/sitemap+xml", "text/plain"}
# Include transition ranges and special assignments across Python versions.
_RESTRICTED = tuple(
    ip_network(net)
    for net in (
        "192.0.0.0/24",
        "192.88.99.0/24",
        "168.63.129.16/32",
        "2001::/23",
        "2002::/16",
        "3fff::/20",
    )
)


def _public(address: str) -> bool:
    ip = ip_address(address)
    if isinstance(ip, IPv6Address) and ip not in ip_network("2000::/3"):
        return False
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not any(ip in network for network in _RESTRICTED)
    )


class PublicTransport(httpx.AsyncHTTPTransport):
    """Resolve at the transport boundary and pin TCP connections per (ip, sni)."""

    MAX_SCOPES = 16

    def __init__(self) -> None:
        # P3-3: keep-alive pools are scoped strictly to (resolved_ip, sni_host)
        # so connections are never reused across mismatched TLS origins or IPs.
        super().__init__(
            trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)
        )
        self._scoped_pools: dict[tuple[str, str], httpx.AsyncHTTPTransport] = {}

    async def __aexit__(self, *args: object) -> None:
        # HTTPX's inherited context exit closes only the base transport pool.
        await self.aclose()

    async def aclose(self) -> None:
        for pool in self._scoped_pools.values():
            await pool.aclose()
        self._scoped_pools.clear()
        await super().aclose()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Check all answers before sending any bytes, even on redirects."""
        url = request.url
        host = url.raw_host.decode("ascii")
        # Awaiting DNS yields control so other pages can progress concurrently.
        async with asyncio.timeout(request.extensions["timeout"]["connect"]):
            answers = await asyncio.get_running_loop().getaddrinfo(
                host,
                url.port or (443 if url.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        addresses: list[str] = [str(entry[4][0]) for entry in answers]
        if not addresses or not all(map(_public, addresses)):
            raise WebsiteFetchError("Restricted network destination.")
        # Keep the HTTP Host header and TLS certificate check on the original name.
        # A numeric connection target prevents a second, potentially different lookup.
        target = next((a for a in addresses if ":" not in a), addresses[0])
        pinned = httpx.Request(
            request.method,
            url.copy_with(host=target),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        scope_key = (target, host)
        pool = self._scoped_pools.get(scope_key)
        if pool is None:
            # Never evict a pool with live streams or share TLS across hostnames.
            if len(self._scoped_pools) >= self.MAX_SCOPES:
                raise WebsiteFetchError("Connection scope limit reached.")
            pool = httpx.AsyncHTTPTransport(
                trust_env=False,
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            )
            self._scoped_pools[scope_key] = pool
        return await pool.handle_async_request(pinned)


@dataclass(frozen=True)
class Document:
    """Final location and bounded response body."""

    url: str
    body: bytes
    charset: str | None


async def _body(response: httpx.Response, limit: int) -> bytes:
    """Bound memory even when the server omits Content-Length."""
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise WebsiteFetchError("Unexpected content encoding.")
    cl_raw = response.headers.get("content-length", "").strip()
    if cl_raw.isascii() and cl_raw.isdecimal() and int(cl_raw) > limit:
        raise WebsiteFetchError("Response too large.")
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > limit:
            raise WebsiteFetchError("Response too large.")
        data.extend(chunk)
    return bytes(data)


class Fetcher:
    """Share one async client for the lifetime of a scan."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = httpx.AsyncClient(
            transport=PublicTransport(),
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(
                self.settings.request_timeout, connect=self.settings.connect_timeout
            ),
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        )

    async def __aenter__(self) -> "Fetcher":
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        await self._client.aclose()

    async def fetch(
        self,
        url: str,
        *,
        robots: bool = False,
        sitemap: bool = False,
        script: bool = False,
        stylesheet: bool = False,
        markdown: bool = False,
        json_doc: bool = False,
        allowed: RequestPolicy | None = None,
    ) -> Document:
        """Apply a total deadline across DNS, redirects and streamed reads."""
        try:
            async with asyncio.timeout(self.settings.request_timeout):
                media = {"text/plain"} if robots else _XML if sitemap else _HTML
                if markdown:
                    media = {"text/plain", "text/markdown"}
                if json_doc:
                    media = {
                        "application/json",
                        "application/openapi+json",
                        "text/plain",
                    }
                if stylesheet:
                    media = {"text/css"}
                if script:
                    media = {
                        "text/javascript",
                        "application/javascript",
                        "application/ecmascript",
                    }
                return await self._request(url, media, allowed)
        except (httpx.TimeoutException, TimeoutError):
            raise WebsiteTimeoutError("Website request timed out.") from None
        except (
            httpx.HTTPError,
            httpx.InvalidURL,
            OSError,
            ValueError,
            InvalidURLError,
        ):
            raise WebsiteFetchError("Website request failed.") from None

    async def _request(
        self, url: str, accepted: set[str], allowed: RequestPolicy | None
    ) -> Document:
        visited: set[str] = set()
        while True:
            # Apply policy to the path HTTPX actually sends, including dot removal.
            url = str(httpx.URL(validate_url(url)))
            if url in visited or len(visited) > self.settings.max_redirects:
                raise WebsiteFetchError("Redirect loop or limit exceeded.")
            if allowed is not None and not await allowed(url):
                raise WebsiteFetchError("Destination rejected by crawl policy.")
            visited.add(url)
            # Closing each stream also releases rejected and redirected responses.
            async with self._client.stream("GET", url) as response:
                status = response.status_code
                logger.debug("Received HTTP status %d", status)
                if response.has_redirect_location:
                    location = response.headers["location"]
                    if not location.strip():
                        raise WebsiteFetchError("Missing redirect target.")
                    url = urljoin(url, location)
                    continue
                if not response.is_success:
                    raise WebsiteFetchError(
                        "Unexpected HTTP status.",
                        status,
                        retry_after="retry-after" in response.headers,
                    )
                media = (
                    response.headers.get("content-type", "")
                    .partition(";")[0]
                    .strip()
                    .lower()
                )
                if media not in accepted:
                    raise WebsiteFetchError("Unexpected content type.")
                body = await _body(response, self.settings.max_response_bytes)
                return Document(url, body, response.charset_encoding)
