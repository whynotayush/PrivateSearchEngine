"""Text cleaning and normalization utilities."""

from __future__ import annotations

import re
import unicodedata

_MULTISPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTINEWLINE_RE = re.compile(r"\n{3,}")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>", re.I | re.S)
_HTML_TAG_RE = re.compile(
    r"</?(?:a|abbr|b|blockquote|br|code|div|em|font|h[1-6]|hr|i|img|li|mark|"
    r"ol|p|pre|s|script|small|span|strong|style|sub|sup|u|ul)\b[^>]*>",
    re.I,
)


def clean_text(raw: str) -> str:
    """Normalize Unicode (NFKC), strip control chars, and preserve clean paragraph breaks."""
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKC", raw)
    cleaned = _CONTROL_RE.sub("", normalized)
    lines = [_MULTISPACE_RE.sub(" ", line).strip() for line in cleaned.splitlines()]
    joined = "\n".join(lines)
    return _MULTINEWLINE_RE.sub("\n\n", joined).strip()


def clean_code_block(raw: str) -> str:
    """Normalize line endings and control chars while preserving code indentation."""
    if not raw:
        return ""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_RE.sub("", normalized)
    return "\n".join(line.rstrip() for line in cleaned.splitlines()).strip("\n")


def clean_inline(raw: str) -> str:
    """Clean single-line text such as titles, headings, and descriptions safely."""
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKC", raw)
    cleaned = _CONTROL_RE.sub("", normalized)
    cleaned = _SCRIPT_STYLE_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    return _MULTISPACE_RE.sub(" ", cleaned.replace("\n", " ")).strip()
