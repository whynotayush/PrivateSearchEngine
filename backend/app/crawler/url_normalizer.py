"""URL normalization and canonicalization utilities."""

from __future__ import annotations

import posixpath
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
    }
)
_MULTI_SLASH_RE = re.compile(r"/{2,}")


def normalize_url(url: str, base_url: str | None = None) -> str:
    """Normalize a URL into a canonical deduplication form.

    - Resolves relative URLs against base_url when supplied.
    - Rejects unsupported schemes, embedded credentials, and invalid ports.
    - Lowercases scheme and hostname (with IDNA punycode encoding for non-ASCII hosts).
    - Removes default ports (:80 for http, :443 for https) and fragment identifiers.
    - Collapses redundant slashes and dot-segments in paths, defaulting empty path to '/'.
    - Strips common tracking query parameters and sorts remaining parameters.
    """
    resolved = urljoin(base_url, url.strip()) if base_url else url.strip()
    parts = urlsplit(resolved)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme for normalization: '{parts.scheme}'")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Embedded credentials in URLs are forbidden")

    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError(f"URL is missing hostname: '{url}'")

    try:
        ascii_host = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        ascii_host = hostname

    formatted_host = f"[{ascii_host}]" if ":" in ascii_host else ascii_host
    port = parts.port
    if port is not None and (port < 1 or port > 65535):
        raise ValueError(f"Port {port} out of valid range")
    is_default_port = (
        port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    )
    netloc = formatted_host if is_default_port else f"{formatted_host}:{port}"

    raw_path = _MULTI_SLASH_RE.sub("/", parts.path or "/")
    normalized_path = posixpath.normpath(raw_path)
    if raw_path.endswith("/") and not normalized_path.endswith("/"):
        normalized_path += "/"
    if not normalized_path.startswith("/"):
        normalized_path = "/" + normalized_path

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    filtered_params.sort(key=lambda pair: (pair[0], pair[1]))
    normalized_query = urlencode(filtered_params, doseq=True)

    return urlunsplit((scheme, netloc, normalized_path, normalized_query, ""))


def extract_host(url: str) -> str:
    """Extract normalized lowercase hostname from a URL."""
    parts = urlsplit(url)
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError(f"URL is missing hostname: '{url}'")
    return host
