"""Local, privacy-preserving related-query expansion from top result titles and headings."""

from __future__ import annotations

import re
from collections import Counter

from app.indexing.language_profiles import LANGUAGE_STOPWORDS, normalize_lang_code
from app.indexing.tokenizer import ENGLISH_STOPWORDS, TextAnalyzer

_SURFACE_WORD_RE = re.compile(r"(?:[^\W_\d]|[\u0900-\u0d7f]){2,28}", re.UNICODE)


def extract_related_terms(
    *,
    docs_text: list[str],
    query_terms: set[str],
    analyzer: TextAnalyzer,
    limit: int = 5,
    language: str | None = None,
) -> list[str]:
    """Extract co-occurring salient terms from top matching titles/headings (zero network)."""
    if not docs_text or limit <= 0:
        return []

    lang = normalize_lang_code(language)
    active_sw = ENGLISH_STOPWORDS | LANGUAGE_STOPWORDS.get(lang, frozenset())
    stemmed_query = {analyzer.normalize_term(t, language=lang) for t in query_terms if t} | {
        t.lower() for t in query_terms if t
    }

    counts: Counter[str] = Counter()
    display_form: dict[str, str] = {}
    for text in docs_text[:12]:
        seen_in_doc: set[str] = set()
        for match in _SURFACE_WORD_RE.finditer(text):
            raw = match.group(0)
            low = raw.lower()
            if len(low) < 2 or low in active_sw or low in stemmed_query:
                continue
            norm = analyzer.normalize_term(low, language=lang)
            if not norm or norm in stemmed_query or norm in seen_in_doc:
                continue
            seen_in_doc.add(norm)
            counts[norm] += 1
            if norm not in display_form:
                display_form[norm] = low

    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], display_form[kv[0]]))
    return [display_form[norm] for norm, _ in ranked[:limit]]
