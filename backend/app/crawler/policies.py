"""Crawl policy definitions and domain/content-type enforcement."""

from __future__ import annotations

from dataclasses import dataclass, field

ALLOWED_HTML_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})


@dataclass(frozen=True, slots=True)
class CrawlPolicy:
    """Configurable boundaries for a crawl job."""

    max_depth: int = 1
    max_pages: int = 20
    allowed_domains: frozenset[str] = field(default_factory=frozenset)
    blocked_domains: frozenset[str] = field(default_factory=frozenset)
    default_delay_seconds: float = 1.0
    respect_robots: bool = True
    allow_loopback_in_tests: bool = False
    max_concurrency: int = 4
    max_per_domain_concurrency: int = 1
    timeout_seconds: float = 10.0
    max_redirects: int = 5
    max_response_bytes: int = 2_097_152
    max_retries: int = 2


def _host_matches_domain(host: str, rule_domain: str) -> bool:
    normalized_host = host.lower().strip(".")
    normalized_rule = rule_domain.lower().strip(".")
    if not normalized_rule:
        return False
    return normalized_host == normalized_rule or normalized_host.endswith(f".{normalized_rule}")


def is_domain_permitted(host: str, policy: CrawlPolicy) -> bool:
    """Check whether host passes blocklist and optional allowlist checks."""
    normalized = host.lower().strip(".")
    if any(_host_matches_domain(normalized, blocked) for blocked in policy.blocked_domains):
        return False
    if policy.allowed_domains:
        return any(_host_matches_domain(normalized, allowed) for allowed in policy.allowed_domains)
    return True


def parse_content_type_mime(header_value: str | None) -> str:
    """Extract normalized MIME type without parameters (e.g. charset)."""
    if not header_value:
        return ""
    return header_value.split(";", 1)[0].strip().lower()


def is_content_type_supported(header_value: str | None) -> bool:
    """Return True when HTTP Content-Type represents HTML or XHTML content."""
    mime = parse_content_type_mime(header_value)
    return mime in ALLOWED_HTML_CONTENT_TYPES
