"""Exercise real HTTPX request handling with mocked DNS and socket transport."""

import asyncio
import ssl
from unittest.mock import AsyncMock

import httpx
import pytest

from agentready.analyzer.fetcher import Fetcher, PublicTransport
from agentready.core.config import Settings
from agentready.core.exceptions import WebsiteFetchError, WebsiteTimeoutError

URL = "https://site.example/"
HTML = {"Content-Type": "Text/HTML; charset=UTF-8"}
PUBLIC = "93.184.216.34"


def answers(*ips: str) -> list[tuple]:
    return [(0, 0, 0, "", (ip, 443)) for ip in ips]


@pytest.fixture(scope="module")
def tls() -> ssl.SSLContext:
    """Load the certificate bundle once for the mocked transport."""
    return httpx.create_ssl_context(trust_env=False)


@pytest.fixture
def network(
    monkeypatch: pytest.MonkeyPatch, tls: ssl.SSLContext
) -> tuple[AsyncMock, AsyncMock]:
    monkeypatch.setattr(
        "httpx._transports.default.create_ssl_context", lambda **kwargs: tls
    )
    dns = AsyncMock(return_value=answers(PUBLIC))
    send = AsyncMock(return_value=httpx.Response(200, headers=HTML, content=b"ok"))
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", dns)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    return dns, send


async def fetch(**settings: int) -> bytes:
    async with Fetcher(
        Settings(_env_file=None, connect_timeout=5, **settings)
    ) as client:
        return (await client.fetch(URL)).body


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "172.16.1.1",
        "192.168.1.1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "192.0.2.1",
        "168.63.129.16",
        "::",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "2001:db8::1",
    ],
)
def test_mixed_dns_rejected(network: tuple, ip: str) -> None:
    dns, send = network
    dns.return_value = answers(PUBLIC, ip)
    with pytest.raises(WebsiteFetchError, match="Restricted"):
        asyncio.run(fetch())
    send.assert_not_called()


@pytest.mark.parametrize("ip", [PUBLIC, "2606:4700:4700::1111"])
def test_pinned_transport(network: tuple, ip: str) -> None:
    dns, send = network
    dns.return_value = answers(ip)
    assert asyncio.run(fetch(max_response_bytes=2)) == b"ok"
    request = send.call_args.args[0]
    assert request.url.host == ip
    assert (
        request.headers["host"] == request.extensions["sni_hostname"] == "site.example"
    )
    assert request.extensions["timeout"]["connect"] == 5


def redirect(path: str) -> httpx.Response:
    return httpx.Response(302, headers={"Location": path})


def test_rebinding_after_redirect(network: tuple) -> None:
    dns, send = network
    send.return_value = redirect("/other")
    dns.side_effect = [answers(PUBLIC), answers("127.0.0.1")]
    with pytest.raises(WebsiteFetchError, match="Restricted"):
        asyncio.run(fetch())
    assert send.await_count == 1


def test_relative_redirect(network: tuple) -> None:
    _, send = network
    send.side_effect = [redirect("/other"), send.return_value]
    assert asyncio.run(fetch(max_redirects=1)) == b"ok"
    assert send.call_args.args[0].url.path == "/other"


@pytest.mark.parametrize(
    "responses",
    [
        [redirect("/")],
        [redirect("/1"), redirect("/2")],
        [redirect("file:///etc")],
        [httpx.Response(200)],
        [httpx.Response(200, headers={"Content-Type": "text/htmlfake"})],
        [httpx.Response(200, headers={**HTML, "Content-Encoding": "gzip"})],
        [httpx.Response(200, headers={**HTML, "Content-Length": "50"})],
    ],
)
def test_bad_responses(network: tuple, responses: list) -> None:
    network[1].side_effect = responses
    with pytest.raises(WebsiteFetchError):
        asyncio.run(fetch(max_redirects=1, max_response_bytes=10))


class Chunks(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"123"
        yield b"456"


def test_stream_limit(network: tuple) -> None:
    network[1].return_value = httpx.Response(200, headers=HTML, stream=Chunks())
    with pytest.raises(WebsiteFetchError, match="large"):
        asyncio.run(fetch(max_response_bytes=5))


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout, httpx.ConnectTimeout, TimeoutError]
)
def test_timeout(network: tuple, error: type[Exception]) -> None:
    network[1].side_effect = error("private-marker")
    with pytest.raises(WebsiteTimeoutError) as caught:
        asyncio.run(fetch())
    assert "private-marker" not in str(caught.value)


def test_http_error(network: tuple) -> None:
    network[1].return_value = httpx.Response(503)
    with pytest.raises(WebsiteFetchError) as caught:
        asyncio.run(fetch())
    assert caught.value.status_code == 503


def test_pools_resolve_each_time_and_bound_new_scopes(
    network: tuple[AsyncMock, AsyncMock],
) -> None:
    dns, send = network

    async def exercise() -> None:
        transport = PublicTransport()
        transport.MAX_SCOPES = 2
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(URL)
            await client.get(URL)
            assert len(transport._scoped_pools) == 1
            await client.get("https://other.example/")
            assert len(transport._scoped_pools) == 2
            dns.return_value = answers("8.8.8.8")
            with pytest.raises(WebsiteFetchError, match="scope limit"):
                await client.get(URL)
            dns.return_value = answers("127.0.0.1")
            with pytest.raises(WebsiteFetchError, match="Restricted"):
                await client.get(URL)
        assert not transport._scoped_pools

    asyncio.run(exercise())
    assert dns.await_count == 5
    assert send.await_count == 3
