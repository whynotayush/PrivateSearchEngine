"""Input validation and sanitization helpers."""

from __future__ import annotations

import ipaddress
import re
from datetime import date

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})$|^localhost$"
)
_LANG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$", re.IGNORECASE)
_FTS5_TOKEN_RE = re.compile(r"[^\w]+", re.UNICODE)


def sanitize_text_input(raw: str, *, max_length: int = 512) -> str:
    """Strip control characters and normalize outer whitespace."""
    cleaned = _CONTROL_CHARS_RE.sub("", raw).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip()
    return cleaned


def validate_domain_filter(domain: str | None) -> str | None:
    """Normalize and validate an optional domain filter."""
    if domain is None:
        return None
    cleaned = sanitize_text_input(domain, max_length=255).lower().rstrip(".")
    if not cleaned:
        return None
    if not _DOMAIN_RE.match(cleaned):
        try:
            ipaddress.ip_address(cleaned)
        except ValueError as exc:
            raise ValueError(f"Invalid domain filter '{domain}'") from exc
    return cleaned


def validate_language_filter(language: str | None) -> str | None:
    """Normalize and validate an optional BCP-47 language code filter."""
    if language is None:
        return None
    cleaned = sanitize_text_input(language, max_length=32).lower()
    if not cleaned:
        return None
    if not _LANG_RE.match(cleaned):
        raise ValueError(f"Invalid language filter '{language}'")
    return cleaned


def validate_date_range(date_from: date | None, date_to: date | None) -> None:
    """Ensure optional date range bounds are chronologically ordered."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValueError("date_from must be on or before date_to")


def escape_fts5_term(term: str, prefix: bool = False) -> str:
    """Escape a single term safely for SQLite FTS5 MATCH queries."""
    cleaned = _FTS5_TOKEN_RE.sub("", term)
    if not cleaned:
        return ""
    quoted = '"' + cleaned.replace('"', '""') + '"'
    return f"{quoted}*" if prefix else quoted
