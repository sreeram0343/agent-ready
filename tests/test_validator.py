"""Contract tests for offline URL validation."""

import pytest

from agentready.analyzer.validator import validate_url
from agentready.core.exceptions import InvalidURLError


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  HTTPS://Example.COM.:443  ", "https://example.com/"),
        ("http://Example.COM:80/#section", "http://example.com/"),
        ("https://example.com:80/A//B/", "https://example.com:80/A//B/"),
        ("http://localhost:08000", "http://localhost:8000/"),
        ("http://127.0.0.1:1", "http://127.0.0.1:1/"),
        ("https://[2001:0DB8::0001]:65535", "https://[2001:db8::1]:65535/"),
        ("http://[::1]:80", "http://[::1]/"),
        (
            "https://bücher.example/é?q=茶",
            "https://xn--bcher-kva.example/%C3%A9?q=%E8%8C%B6",
        ),
        (
            "https://a-b.example/a%2Fb?q=1&q=2+3&x=#top",
            "https://a-b.example/a%2Fb?q=1&q=2+3&x=",
        ),
        ("http://example.com?x=/a?b", "http://example.com/?x=/a?b"),
        ("https://example.com?#x", "https://example.com/?"),
        ("https://example.com#?x", "https://example.com/"),
    ],
)
def test_normalization(raw: str, expected: str) -> None:
    normalized = validate_url(raw)
    assert normalized == expected
    assert validate_url(normalized) == normalized


@pytest.mark.parametrize(
    "raw",
    [
        None,
        42,
        b"https://example.com",
        "",
        "   ",
        "example.com",
        "//example.com",
        "/relative",
        "ftp://example.com",
        "file:///tmp",
        "javascript:alert(1)",
        "http:",
        "https:///path",
        "https://?q=a",
        "http://:80",
        "https://@example.com",
        "http://user@example.com",
        "http://a b.com",
        "https://example.com/a b",
        "http://ex\nample.com",
        "\thttps://example.com",
        "https://example.com/\x00",
        "https://example.com/\x7f",
        "http://example.com\\path",
        "https://example.com/%",
        "https://example.com?q=%gg",
        "https://ex%41mple.com",
        "http://example.com:",
        "http://example.com:0",
        "http://example.com:65536",
        "http://example.com:-1",
        "http://example.com:abc",
        "http://example.com:1:2",
        "http://[::1",
        "http://[::1]junk",
        "http://[::1]:",
        "http://::1",
        "http://[fe80::1%25eth0]",
        "http://[v1.a]",
        "http://[127.0.0.1]",
        "http://999.1.1.1",
        "http://127.1",
        "http://0177.0.0.1",
        "http://0x7f000001",
        "http://2130706433",
        "http://.",
        "http://a..b",
        "http://.example.com",
        "http://-example.com",
        "http://example-.com",
        "http://exam_ple.org",
        "http://xn--a.example",
        "https://faß.example",
        "https://prefix[::1]",
        "http://" + "a" * 64 + ".org",
        "http://" + ".".join(["a" * 63] * 4),
        "http://example.com/\ud800",
    ],
)
def test_invalid_input(raw: object) -> None:
    with pytest.raises(InvalidURLError):
        validate_url(raw)  # type: ignore[arg-type]  # Exercise the runtime boundary.


@pytest.mark.parametrize(
    "authority", ["user:private-marker@example.com", "example.com:private-marker"]
)
def test_errors_do_not_echo_input(
    authority: str, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(InvalidURLError) as error:
        validate_url(f"https://{authority}/?token=private-marker")
    assert "private-marker" not in str(error.value)
    assert "private-marker" not in caplog.text
