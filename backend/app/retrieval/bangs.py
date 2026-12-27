"""Local-only search bang shortcuts (!kw, !hyb, !sem, !date, !en, !fr, !es, !de, !strict)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ParsedBangs:
    """Resolved local query directives extracted from leading/trailing bang tokens."""

    cleaned_query: str
    mode: str | None = None
    sort: str | None = None
    safe_search: str | None = None
    language: str | None = None
    vertical: str | None = None
    applied: tuple[str, ...] = ()


_MODE_BANGS: dict[str, str] = {
    "!kw": "keyword",
    "!keyword": "keyword",
    "!hyb": "hybrid",
    "!hybrid": "hybrid",
    "!sem": "semantic",
    "!semantic": "semantic",
}
_SORT_BANGS: dict[str, str] = {
    "!date": "date",
    "!latest": "date",
    "!rel": "relevance",
}
_SAFE_BANGS: dict[str, str] = {
    "!strict": "strict",
    "!safeoff": "off",
    "!mod": "moderate",
}
_VERTICAL_BANGS: dict[str, str] = {
    "!code": "code",
    "!img": "images",
    "!images": "images",
    "!docs": "docs",
    "!news": "news",
    "!doc": "documents",
}
_LANG_BANGS: frozenset[str] = frozenset(
    {"en", "fr", "es", "de", "zh", "ja", "ko", "pt", "it", "hi", "bn", "or"}
)


def parse_local_bangs(raw_query: str) -> ParsedBangs:
    """Strip recognized local !bang directives without ever redirecting externally."""
    tokens = raw_query.strip().split()
    if not tokens:
        return ParsedBangs(cleaned_query="")

    mode: str | None = None
    sort: str | None = None
    safe_search: str | None = None
    language: str | None = None
    vertical: str | None = None
    applied: list[str] = []
    remaining: list[str] = []

    for tok in tokens:
        low = tok.lower()
        if low in _MODE_BANGS and mode is None:
            mode = _MODE_BANGS[low]
            applied.append(low)
        elif low in _SORT_BANGS and sort is None:
            sort = _SORT_BANGS[low]
            applied.append(low)
        elif low in _SAFE_BANGS and safe_search is None:
            safe_search = _SAFE_BANGS[low]
            applied.append(low)
        elif low in _VERTICAL_BANGS and vertical is None:
            vertical = _VERTICAL_BANGS[low]
            applied.append(low)
        elif low.startswith("!") and low[1:] in _LANG_BANGS and language is None:
            language = low[1:]
            applied.append(low)
        else:
            remaining.append(tok)

    return ParsedBangs(
        cleaned_query=" ".join(remaining).strip(),
        mode=mode,
        sort=sort,
        safe_search=safe_search,
        language=language,
        vertical=vertical,
        applied=tuple(applied),
    )
