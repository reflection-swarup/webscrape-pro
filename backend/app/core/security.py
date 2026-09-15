"""SSRF protection and target-URL validation.

Users submit arbitrary URLs, so every fetch must be proven safe *before* a socket
is opened (design document section 12). The guarantees implemented here:

1.  Only ``http``/``https`` schemes are accepted.
2.  Embedded credentials (``http://user:pass@host``) are rejected.
3.  Only standard web ports are allowed, so the scraper cannot be used to probe
    internal services such as Redis (6379) or Postgres (5432).
4.  The hostname is resolved and **every** returned address must be a public,
    globally-routable IP. Loopback, private, link-local (including the cloud
    metadata address 169.254.169.254), CGNAT, multicast and reserved ranges are
    all refused.
5.  The verified IP is returned to the caller so the HTTP client can connect to
    that exact address. Re-resolving at connect time would reopen a DNS-rebinding
    window between validation and connection.
6.  Redirects are never followed by the HTTP client itself; each hop is re-run
    through :func:`validate_target_url` by the fetcher.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from app.core.config import settings
from app.core.errors import BlockedURLError, InvalidURLError

ALLOWED_SCHEMES = frozenset({"http", "https"})

# Standard web ports only. Anything else would let a user aim the scraper at an
# internal service that merely happens to speak HTTP.
ALLOWED_PORTS = frozenset({80, 443, 8080, 8443})

DEFAULT_PORTS = {"http": 80, "https": 443}

# Hostnames that must never be resolved, even if DNS would answer.
BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "instance-data",
        # Internal service names used by this docker-compose stack.
        "postgres",
        "redis",
        "api",
        "worker",
    }
)

# Internal TLDs that only ever point somewhere inside a private network.
BLOCKED_TLD_SUFFIXES = (".local", ".internal", ".localdomain", ".home.arpa", ".lan")

CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")


@dataclass(frozen=True)
class SafeURL:
    """A URL that has passed every SSRF check, plus the address it resolved to."""

    url: str
    scheme: str
    hostname: str
    port: int
    ip: str
    family: int

    @property
    def netloc(self) -> str:
        if self.port == DEFAULT_PORTS.get(self.scheme):
            return self.hostname
        return f"{self.hostname}:{self.port}"

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.netloc}"


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only for addresses that are safe to connect to."""
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False

    if isinstance(ip, ipaddress.IPv6Address):
        # Unwrap IPv4-mapped (::ffff:a.b.c.d) and 6to4 (2002::/16) addresses,
        # which would otherwise smuggle a private IPv4 target past the checks.
        if ip.ipv4_mapped is not None:
            return _is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return _is_public_ip(ip.sixtofour)
        if ip.teredo is not None:
            return all(_is_public_ip(part) for part in ip.teredo)
        if ip.is_site_local:
            return False
    else:
        # 100.64.0.0/10 (CGNAT) is not flagged by is_private on every Python
        # version, and 0.0.0.0/8 is a loopback alias on Linux.
        if ip in CGNAT_NETWORK or ip in THIS_NETWORK:
            return False

    return True


def _resolve(hostname: str, port: int) -> list[tuple[int, str]]:
    """Resolve a hostname to a de-duplicated list of ``(family, ip)`` pairs."""
    try:
        infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise InvalidURLError(
            "The hostname in the submitted URL could not be resolved.",
            detail=f"getaddrinfo failed for {hostname!r}: {exc}",
        ) from exc

    resolved: list[tuple[int, str]] = []
    for family, _type, _proto, _canonname, sockaddr in infos:
        entry = (family, sockaddr[0])
        if entry not in resolved:
            resolved.append(entry)

    if not resolved:
        raise InvalidURLError("The hostname in the submitted URL could not be resolved.")
    return resolved


def validate_target_url(raw_url: str) -> SafeURL:
    """Validate a user-supplied URL and resolve it to a verified public address.

    Raises :class:`InvalidURLError` for malformed input and
    :class:`BlockedURLError` for anything pointing inside a private network.
    """
    if not raw_url or not raw_url.strip():
        raise InvalidURLError("A target URL is required.")

    parsed = urlparse(raw_url.strip())

    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise InvalidURLError("Only http:// and https:// URLs can be scraped.")

    if parsed.username or parsed.password:
        raise InvalidURLError("URLs containing credentials are not accepted.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise InvalidURLError("The submitted URL has no hostname.")

    try:
        port = parsed.port or DEFAULT_PORTS[scheme]
    except ValueError as exc:  # non-numeric port
        raise InvalidURLError("The submitted URL has an invalid port.") from exc

    if port not in ALLOWED_PORTS:
        raise BlockedURLError(
            f"Port {port} is not allowed. Only standard web ports may be scraped."
        )

    if settings.allow_private_networks:
        # Development escape hatch used by the test-suite and local demo sites.
        # It is never enabled in the production compose profile.
        return SafeURL(
            url=urlunparse(parsed),
            scheme=scheme,
            hostname=hostname,
            port=port,
            ip=hostname,
            family=socket.AF_INET,
        )

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(BLOCKED_TLD_SUFFIXES):
        raise BlockedURLError("This host is not reachable from the scraping service.")

    # A literal IP in the URL skips DNS but must still be public.
    try:
        literal = ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        literal = None

    if literal is not None:
        if not _is_public_ip(literal):
            raise BlockedURLError(
                "Private, loopback and link-local addresses cannot be scraped."
            )
        return SafeURL(
            url=urlunparse(parsed),
            scheme=scheme,
            hostname=hostname,
            port=port,
            ip=str(literal),
            family=socket.AF_INET6 if literal.version == 6 else socket.AF_INET,
        )

    resolved = _resolve(hostname, port)

    # Every address the name resolves to must be public: a host with one public
    # and one private A-record must not be scrapable at all.
    for _family, ip_text in resolved:
        if not _is_public_ip(ipaddress.ip_address(ip_text)):
            raise BlockedURLError(
                "This hostname resolves to a private network address and cannot be scraped."
            )

    family, ip_text = resolved[0]
    return SafeURL(
        url=urlunparse(parsed),
        scheme=scheme,
        hostname=hostname,
        port=port,
        ip=ip_text,
        family=family,
    )


def is_same_site(first: str, second: str) -> bool:
    """True when two URLs share a host, used to bound pagination to one site."""
    a = (urlparse(first).hostname or "").lower().rstrip(".")
    b = (urlparse(second).hostname or "").lower().rstrip(".")
    if not a or not b:
        return False
    if a == b:
        return True
    return a.split(".")[-2:] == b.split(".")[-2:]
