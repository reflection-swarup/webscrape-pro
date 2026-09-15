"""SSRF guard tests.

These are the highest-value tests in the suite: the guard is the only thing
standing between a user-submitted URL and the internal network.
"""

from __future__ import annotations

import pytest

from app.core import security
from app.core.errors import BlockedURLError, InvalidURLError
from app.core.security import is_same_site, validate_target_url


@pytest.fixture(autouse=True)
def _enforce_ssrf_checks(monkeypatch):
    """The suite runs with the dev escape hatch on; this module needs it off."""
    monkeypatch.setattr(security.settings, "allow_private_networks", False)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://localhost:8080/",
        "http://[::1]/",
        "http://10.1.2.3/",
        "http://192.168.0.1/",
        "http://172.16.5.4/",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://100.64.0.1/",  # CGNAT
        "http://0.0.0.0/",
        "http://[::ffff:127.0.0.1]/",  # IPv4-mapped IPv6
        "http://[fd00::1]/",  # unique local address
        "http://[fe80::1]/",  # link-local
        "http://redis/",  # internal compose service name
        "http://postgres:5432/",
        "https://something.internal/",
        "https://printer.local/",
    ],
)
def test_private_and_internal_targets_are_blocked(url):
    with pytest.raises((BlockedURLError, InvalidURLError)):
        validate_target_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "gopher://example.com/",
        "javascript:alert(1)",
        "http://user:password@example.com/",
        "http://",
        "not-a-url",
        "",
        "   ",
    ],
)
def test_malformed_or_unsupported_urls_are_rejected(url):
    with pytest.raises((InvalidURLError, BlockedURLError)):
        validate_target_url(url)


@pytest.mark.parametrize("port", [22, 3306, 5432, 6379, 9200, 27017, 11211])
def test_non_web_ports_are_blocked(port):
    """The scraper must not double as an internal port scanner."""
    with pytest.raises(BlockedURLError):
        validate_target_url(f"http://93.184.216.34:{port}/")


def test_public_ip_literal_is_allowed():
    safe = validate_target_url("http://93.184.216.34/index.html")
    assert safe.ip == "93.184.216.34"
    assert safe.port == 80
    assert safe.scheme == "http"


def test_hostname_resolving_to_private_address_is_blocked(monkeypatch):
    """A public name with a private A-record must not be scrapable."""
    import socket

    monkeypatch.setattr(
        security,
        "_resolve",
        lambda host, port: [(socket.AF_INET, "10.0.0.5")],
    )
    with pytest.raises(BlockedURLError):
        validate_target_url("https://rebind.example.com/")


def test_mixed_public_and_private_answers_are_blocked(monkeypatch):
    """One private answer poisons the whole name, even if another is public."""
    import socket

    monkeypatch.setattr(
        security,
        "_resolve",
        lambda host, port: [
            (socket.AF_INET, "93.184.216.34"),
            (socket.AF_INET, "127.0.0.1"),
        ],
    )
    with pytest.raises(BlockedURLError):
        validate_target_url("https://mixed.example.com/")


def test_unresolvable_hostname_is_an_invalid_url(monkeypatch):
    import socket

    def boom(*args, **kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(security.socket, "getaddrinfo", boom)
    with pytest.raises(InvalidURLError):
        validate_target_url("https://does-not-exist.example/")


def test_safe_url_origin_omits_default_port(monkeypatch):
    import socket

    monkeypatch.setattr(
        security, "_resolve", lambda host, port: [(socket.AF_INET, "93.184.216.34")]
    )
    safe = validate_target_url("https://example.com/path?a=1")
    assert safe.origin == "https://example.com"
    assert safe.netloc == "example.com"


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("https://shop.com/a", "https://shop.com/b", True),
        ("https://shop.com/a", "https://www.shop.com/b", True),
        ("https://shop.com/a", "https://evil.com/b", False),
        ("https://shop.com/a", "not-a-url", False),
    ],
)
def test_is_same_site(first, second, expected):
    assert is_same_site(first, second) is expected
