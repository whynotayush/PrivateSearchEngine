"""Configurable multi-signal ranking engine for keyword, semantic, and hybrid search."""

from __future__ import annotations

from dataclasses import dataclass

from app.ranking.bm25 import TermScoreDetail
from app.ranking.explanations import RankingExplanation, summarize_signals


@dataclass(frozen=True, slots=True)
class RankingWeights:
    """Configurable ranking hyperparameters."""

    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    rrf_k: int = 60
    keyword_weight: float = 0.65
    semantic_weight: float = 0.35
    freshness_weight: float = 0.10
    pagerank_weight: float = 0.15
    anchor_weight: float = 0.25
    title_boost_weight: float = 1.5
    headings_boost_weight: float = 0.6
    phrase_boost_weight: float = 2.0
    coverage_boost_weight: float = 1.0
    domain_boost_weight: float = 0.5


class RankingEngine:
    """Combines BM25, field relevance, freshness, and RRF into transparent scores."""

    def __init__(self, weights: RankingWeights | None = None) -> None:
        self.weights = weights or RankingWeights()

    def score_keyword_candidate(
        self,
        *,
        term_details: tuple[TermScoreDetail, ...],
        title_match_ratio: float,
        headings_match_ratio: float,
        exact_phrase_match: bool,
        freshness_score: float,
        domain_matched: bool,
        query_coverage_ratio: float,
        pagerank_score: float = 0.0,
        anchor_match_ratio: float = 0.0,
    ) -> tuple[float, RankingExplanation]:
        """Compute composite keyword relevance score and transparent explanation."""
        bm25_sum = sum(d.bm25_component for d in term_details)
        domain_boost = self.weights.domain_boost_weight if domain_matched else 0.0
        phrase_boost = self.weights.phrase_boost_weight if exact_phrase_match else 0.0

        final_score = (
            bm25_sum
            + (title_match_ratio * self.weights.title_boost_weight)
            + (headings_match_ratio * self.weights.headings_boost_weight)
            + (anchor_match_ratio * self.weights.anchor_weight)
            + phrase_boost
            + (query_coverage_ratio * self.weights.coverage_boost_weight)
            + (freshness_score * self.weights.freshness_weight)
            + (pagerank_score * self.weights.pagerank_weight)
            + domain_boost
        )
        rounded_final = round(final_score, 6)
        rounded_bm25 = round(bm25_sum, 6)

        summary = summarize_signals(
            mode="keyword",
            bm25_score=rounded_bm25,
            semantic_similarity=None,
            rrf_keyword_rank=None,
            rrf_semantic_rank=None,
            title_match_ratio=title_match_ratio,
            exact_phrase_match=exact_phrase_match,
            freshness_score=freshness_score,
            domain_boost=domain_boost,
            query_coverage_ratio=query_coverage_ratio,
            pagerank_score=pagerank_score,
            anchor_match_ratio=anchor_match_ratio,
        )

        explanation = RankingExplanation(
            mode="keyword",
            final_score=rounded_final,
            bm25_score=rounded_bm25,
            bm25_k1=self.weights.bm25_k1,
            bm25_b=self.weights.bm25_b,
            term_breakdown=term_details,
            semantic_similarity=None,
            title_match_ratio=round(title_match_ratio, 4),
            headings_match_ratio=round(headings_match_ratio, 4),
            anchor_match_ratio=round(anchor_match_ratio, 4),
            exact_phrase_match=exact_phrase_match,
            freshness_score=freshness_score,
            pagerank_score=round(pagerank_score, 4),
            domain_boost=domain_boost,
            query_coverage_ratio=round(query_coverage_ratio, 4),
            signals_summary=summary,
        )
        return rounded_final, explanation

    def compute_rrf_score(
        self,
        *,
        keyword_rank: int | None,
        semantic_rank: int | None,
        freshness_score: float = 0.0,
        pagerank_score: float = 0.0,
    ) -> float:
        """Compute weighted Reciprocal Rank Fusion score without mixing raw scales."""
        k = self.weights.rrf_k
        total = 0.0
        if keyword_rank is not None:
            total += self.weights.keyword_weight * (1.0 / (k + keyword_rank))
        if semantic_rank is not None:
            total += self.weights.semantic_weight * (1.0 / (k + semantic_rank))
        # Small tie-breaking freshness & authority contributions scaled to RRF order of magnitude
        total += (self.weights.freshness_weight * 0.01) * freshness_score
        total += (self.weights.pagerank_weight * 0.005) * pagerank_score
        return round(total, 8)
