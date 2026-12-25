"""Transparent ranking explanation structures built strictly from calculated signals."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.ranking.bm25 import TermScoreDetail


@dataclass(frozen=True, slots=True)
class RankingExplanation:
    """Auditable breakdown of why a search result achieved its rank and score."""

    mode: str
    final_score: float
    bm25_score: float
    bm25_k1: float
    bm25_b: float
    term_breakdown: tuple[TermScoreDetail, ...] = field(default_factory=tuple)
    semantic_similarity: float | None = None
    rrf_keyword_rank: int | None = None
    rrf_semantic_rank: int | None = None
    rrf_score: float | None = None
    title_match_ratio: float = 0.0
    headings_match_ratio: float = 0.0
    anchor_match_ratio: float = 0.0
    exact_phrase_match: bool = False
    freshness_score: float = 0.0
    pagerank_score: float = 0.0
    proximity_score: float = 0.0
    rerank_score: float | None = None
    domain_boost: float = 0.0
    query_coverage_ratio: float = 0.0
    signals_summary: tuple[str, ...] = field(default_factory=tuple)


def summarize_signals(
    *,
    mode: str,
    bm25_score: float,
    semantic_similarity: float | None,
    rrf_keyword_rank: int | None,
    rrf_semantic_rank: int | None,
    title_match_ratio: float,
    exact_phrase_match: bool,
    freshness_score: float,
    domain_boost: float,
    query_coverage_ratio: float,
    pagerank_score: float = 0.0,
    anchor_match_ratio: float = 0.0,
) -> tuple[str, ...]:
    """Build concise, truthful explanations strictly from observed scoring signals."""
    notes: list[str] = []
    if mode in {"keyword", "hybrid"} and bm25_score > 0.0:
        notes.append(f"BM25 lexical relevance score {bm25_score:.3f}")
    if semantic_similarity is not None:
        notes.append(f"Semantic cosine similarity {semantic_similarity:.3f}")
    if mode == "hybrid" and (rrf_keyword_rank is not None or rrf_semantic_rank is not None):
        kw_part = (
            f"keyword #{rrf_keyword_rank}" if rrf_keyword_rank is not None else "no keyword match"
        )
        sem_part = (
            f"semantic #{rrf_semantic_rank}" if rrf_semantic_rank is not None else "no vector match"
        )
        notes.append(f"RRF fusion ({kw_part}, {sem_part})")
    if exact_phrase_match:
        notes.append("Contains exact query phrase")
    if title_match_ratio > 0.0:
        notes.append(f"Matches {int(round(title_match_ratio * 100))}% of query terms in title")
    if anchor_match_ratio > 0.0:
        notes.append(
            f"Matches {int(round(anchor_match_ratio * 100))}% of query terms in incoming anchors"
        )
    if query_coverage_ratio >= 1.0:
        notes.append("Contains all query terms")
    elif query_coverage_ratio > 0.0:
        notes.append(f"Covers {int(round(query_coverage_ratio * 100))}% of query terms")
    if freshness_score >= 0.5:
        notes.append(f"Recent document freshness factor {freshness_score:.2f}")
    if pagerank_score > 0.0:
        notes.append(f"PageRank link authority {pagerank_score:.3f}")
    if domain_boost > 0.0:
        notes.append(f"Domain query match boost +{domain_boost:.2f}")
    return tuple(notes)
