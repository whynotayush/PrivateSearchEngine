"""SSRF, private IP, and DNS-rebinding protections for outgoing crawler connections."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
DNSResolver = Callable[[str, int], list[IPAddress]]

_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_BENCHMARK_NETWORK = ipaddress.IPv4Network("198.18.0.0/15")
_RELAY_6TO4_NETWORK = ipaddress.IPv4Network("192.88.99.0/24")
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.IPv6Network("64:ff9b:1::/48")
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_NON_STANDARD_IPV4_RE = re.compile(
    r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)){0,3}$", re.I
)


class UnsafeTargetError(ValueError):
    """Raised when a URL or resolved network destination violates network safety rules."""


@dataclass(frozen=True, slots=True)
class ValidatedTarget:
    """Validated HTTP(S) target pinned to a specific checked IP address."""

    url: str
    scheme: str
    host: str
    port: int
    pinned_ip: str
    resolved_ips: tuple[str, ...]

    @property
    def host_header(self) -> str:
        """Return HTTP Host header matching original ASCII host and non-default port."""
        is_default = (self.scheme == "http" and self.port == 80) or (
            self.scheme == "https" and self.port == 443
        )
        formatted_host = f"[{self.host}]" if ":" in self.host else self.host
        return formatted_host if is_default else f"{formatted_host}:{self.port}"

    @property
    def pinned_connect_url(self) -> str:
        """Return URL rewritten to connect directly to validated IP (DNS rebinding guard)."""
        parts = urlsplit(self.url)
        ip_literal = f"[{self.pinned_ip}]" if ":" in self.pinned_ip else self.pinned_ip
        is_default = (self.scheme == "http" and self.port == 80) or (
            self.scheme == "https" and self.port == 443
        )
        netloc = ip_literal if is_default else f"{ip_literal}:{self.port}"
        path = parts.path or "/"
        query = f"?{parts.query}" if parts.query else ""
        return f"{self.scheme}://{netloc}{path}{query}"


def is_forbidden_ip(ip: IPAddress, *, allow_loopback: bool = False) -> bool:
    """Return True if IP address targets private, internal, link-local, or special-use space."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_forbidden_ip(ip.ipv4_mapped, allow_loopback=allow_loopback)
        if ip.sixtofour is not None and is_forbidden_ip(
            ip.sixtofour, allow_loopback=allow_loopback
        ):
            return True
        if ip.teredo is not None:
            client, server = ip.teredo
            if is_forbidden_ip(client, allow_loopback=allow_loopback) or is_forbidden_ip(
                server, allow_loopback=allow_loopback
            ):
                return True
        if ip in _NAT64_WELL_KNOWN or ip in _NAT64_LOCAL:
            embedded_v4 = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            if is_forbidden_ip(embedded_v4, allow_loopback=allow_loopback):
                return True

    if ip.is_loopback:
        return not allow_loopback

    if (
        ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return True

    return bool(
        isinstance(ip, ipaddress.IPv4Address)
        and (ip in _CGNAT_NETWORK or ip in _BENCHMARK_NETWORK or ip in _RELAY_6TO4_NETWORK)
    )


def default_dns_resolver(host: str, port: int) -> list[IPAddress]:
    """Resolve host via OS resolver and return unique parsed IP addresses."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: set[str] = set()
    ips: list[IPAddress] = []
    for info in infos:
        raw_ip = str(info[4][0])
        clean_ip = raw_ip.split("%", 1)[0]
        if clean_ip not in seen:
            seen.add(clean_ip)
            ips.append(ipaddress.ip_address(clean_ip))
    return ips


def validate_url_syntax(url: str) -> tuple[str, str, int]:
    """Validate URL scheme, credentials, IDNA ASCII hostname, and port without network I/O."""
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 2048:
        raise UnsafeTargetError("URL must be non-empty and at most 2048 characters")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise UnsafeTargetError("URL contains control or whitespace characters")

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeTargetError(f"Disallowed URL scheme '{parts.scheme}'")
    if parts.username is not None or parts.password is not None:
        raise UnsafeTargetError("Embedded credentials in URLs are forbidden")
    if not parts.hostname:
        raise UnsafeTargetError("URL is missing a valid hostname")

    raw_host = parts.hostname.lower().rstrip(".")
    if not raw_host:
        raise UnsafeTargetError("URL hostname cannot be empty")
    if "%" in raw_host:
        raise UnsafeTargetError("IPv6 zone identifiers in URLs are forbidden")

    # Reject octal, hex, single-integer, and shorthand IPv4 notations (e.g. 0177.0.0.1, 2130706433)
    if _NON_STANDARD_IPV4_RE.match(raw_host):
        try:
            ipaddress.IPv4Address(raw_host)
        except ValueError as exc:
            raise UnsafeTargetError(f"Non-canonical numeric host rejected: {raw_host}") from exc

    try:
        host = raw_host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise UnsafeTargetError(f"Invalid IDNA hostname: {raw_host}") from exc

    try:
        port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeTargetError("Invalid URL port") from exc

    if port < 1 or port > 65535:
        raise UnsafeTargetError(f"Port {port} out of valid range")

    return scheme, host, port


def validate_url_target(
    url: str,
    *,
    allow_loopback: bool = False,
    resolver: DNSResolver | None = None,
) -> ValidatedTarget:
    """Validate URL syntax, resolve DNS, block private/internal IPs, and pin checked IP."""
    scheme, host, port = validate_url_syntax(url)

    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if is_forbidden_ip(literal_ip, allow_loopback=allow_loopback):
            raise UnsafeTargetError(f"Blocked non-public IP literal: {literal_ip}")
        return ValidatedTarget(
            url=url.strip(),
            scheme=scheme,
            host=host,
            port=port,
            pinned_ip=str(literal_ip),
            resolved_ips=(str(literal_ip),),
        )

    is_internal_name = (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    )
    if not allow_loopback and is_internal_name:
        raise UnsafeTargetError(f"Blocked internal/reserved hostname: {host}")

    resolve_fn = resolver or default_dns_resolver
    try:
        resolved = resolve_fn(host, port)
    except OSError as exc:
        raise UnsafeTargetError(f"DNS resolution failed for host '{host}'") from exc

    if not resolved:
        raise UnsafeTargetError(f"DNS resolution returned no addresses for host '{host}'")

    for ip in resolved:
        if is_forbidden_ip(ip, allow_loopback=allow_loopback):
            raise UnsafeTargetError(f"Host '{host}' resolved to a forbidden non-public IP range")

    return ValidatedTarget(
        url=url.strip(),
        scheme=scheme,
        host=host,
        port=port,
        pinned_ip=str(resolved[0]),
        resolved_ips=tuple(str(ip) for ip in resolved),
    )
