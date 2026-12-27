"""Local sparse Pseudo-Relevance Feedback (RM3/Rocchio-style TF-IDF query expansion)."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from app.indexing.language_profiles import LANGUAGE_STOPWORDS, normalize_lang_code
from app.retrieval.keyword_retriever import RetrievedCandidate

_TERM_RE = re.compile(
    r"(?:[^\W_\d]|[\u0900-\u0d7f]){2,32}",
    re.UNICODE,
)


@dataclass(frozen=True, slots=True)
class PrfTerm:
    """Weighted candidate term extracted from top-ranked pseudo-relevant documents."""

    term: str
    weight: float
    source: str = "prf"


def extract_prf_terms(
    raw_query: str,
    candidates: list[RetrievedCandidate],
    *,
    top_docs: int = 5,
    max_terms: int = 6,
    beta: float = 0.5,
) -> list[PrfTerm]:
    """Compute Rocchio/TF-IDF feedback terms from top results (zero network, multilingual)."""
    if not candidates or top_docs <= 0 or max_terms <= 0:
        return []

    query_terms = {t.lower() for t in _TERM_RE.findall(raw_query)}
    sample = candidates[:top_docs]
    n_docs = len(sample)
    df: Counter[str] = Counter()
    weighted_tf: dict[str, float] = defaultdict(float)

    for rank_idx, cand in enumerate(sample):
        doc = cand.document
        lang = normalize_lang_code(doc.language)
        sw = LANGUAGE_STOPWORDS.get(lang, LANGUAGE_STOPWORDS["en"])
        rank_decay = 1.0 / (rank_idx + 1.0)
        text = f"{doc.title} {doc.title} {doc.headings_text} {doc.meta_description}"
        counts = Counter(
            t.lower()
            for t in _TERM_RE.findall(text)
            if t.lower() not in sw and t.lower() not in LANGUAGE_STOPWORDS["en"]
        )
        for term, tf in counts.items():
            if term in query_terms:
                continue
            df[term] += 1
            weighted_tf[term] += rank_decay * (1.0 + math.log(tf))

    if not weighted_tf:
        return []

    scored: list[tuple[str, float]] = []
    for term, agg in weighted_tf.items():
        # Prefer terms appearing consistently across feedback docs without over-weighting noise
        idf_like = math.log(1.0 + (n_docs / max(1, df[term])))
        consensus = 1.0 + (0.25 * (df[term] - 1))
        score = beta * agg * consensus * max(0.35, idf_like)
        scored.append((term, score))

    scored.sort(key=lambda item: (-item[1], item[0]))
    top = scored[:max_terms]
    max_score = top[0][1] if top else 1.0
    if max_score <= 0:
        return []
    return [PrfTerm(term=term, weight=round(score / max_score, 4)) for term, score in top]
