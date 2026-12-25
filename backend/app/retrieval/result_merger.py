"""Result merger implementing Reciprocal Rank Fusion (RRF) for hybrid search."""

from __future__ import annotations

from app.ranking.explanations import RankingExplanation, summarize_signals
from app.ranking.ranking_engine import RankingEngine
from app.retrieval.keyword_retriever import RetrievedCandidate


def merge_with_rrf(
    *,
    keyword_results: list[RetrievedCandidate],
    semantic_results: list[RetrievedCandidate],
    ranking_engine: RankingEngine,
) -> list[RetrievedCandidate]:
    """Combine keyword and semantic ranked lists via weighted Reciprocal Rank Fusion."""
    kw_by_id: dict[int, tuple[int, RetrievedCandidate]] = {
        cand.document.id: (rank, cand) for rank, cand in enumerate(keyword_results, start=1)
    }
    sem_by_id: dict[int, tuple[int, RetrievedCandidate]] = {
        cand.document.id: (rank, cand) for rank, cand in enumerate(semantic_results, start=1)
    }

    merged: list[RetrievedCandidate] = []
    for doc_id in set(kw_by_id.keys()) | set(sem_by_id.keys()):
        kw_entry = kw_by_id.get(doc_id)
        sem_entry = sem_by_id.get(doc_id)

        kw_rank = kw_entry[0] if kw_entry is not None else None
        sem_rank = sem_entry[0] if sem_entry is not None else None

        base = kw_entry[1] if kw_entry is not None else sem_entry[1]  # type: ignore[index]
        kw_exp = kw_entry[1].explanation if kw_entry is not None else None
        sem_exp = sem_entry[1].explanation if sem_entry is not None else None

        freshness = (
            kw_exp.freshness_score if kw_exp else (sem_exp.freshness_score if sem_exp else 0.0)
        )
        pagerank = float(base.document.pagerank_score or 0.0)
        rrf_score = ranking_engine.compute_rrf_score(
            keyword_rank=kw_rank,
            semantic_rank=sem_rank,
            freshness_score=freshness,
            pagerank_score=pagerank,
        )

        bm25_score = kw_exp.bm25_score if kw_exp else 0.0
        sem_sim = sem_exp.semantic_similarity if sem_exp else None
        title_ratio = kw_exp.title_match_ratio if kw_exp else 0.0
        headings_ratio = kw_exp.headings_match_ratio if kw_exp else 0.0
        anchor_ratio = kw_exp.anchor_match_ratio if kw_exp else 0.0
        exact_phrase = kw_exp.exact_phrase_match if kw_exp else False
        domain_boost = kw_exp.domain_boost if kw_exp else 0.0
        coverage_ratio = kw_exp.query_coverage_ratio if kw_exp else 0.0
        term_breakdown = kw_exp.term_breakdown if kw_exp else ()

        summary = summarize_signals(
            mode="hybrid",
            bm25_score=bm25_score,
            semantic_similarity=sem_sim,
            rrf_keyword_rank=kw_rank,
            rrf_semantic_rank=sem_rank,
            title_match_ratio=title_ratio,
            exact_phrase_match=exact_phrase,
            freshness_score=freshness,
            domain_boost=domain_boost,
            query_coverage_ratio=coverage_ratio,
            pagerank_score=pagerank,
            anchor_match_ratio=anchor_ratio,
        )

        explanation = RankingExplanation(
            mode="hybrid",
            final_score=rrf_score,
            bm25_score=bm25_score,
            bm25_k1=ranking_engine.weights.bm25_k1,
            bm25_b=ranking_engine.weights.bm25_b,
            term_breakdown=term_breakdown,
            semantic_similarity=sem_sim,
            rrf_keyword_rank=kw_rank,
            rrf_semantic_rank=sem_rank,
            rrf_score=rrf_score,
            title_match_ratio=title_ratio,
            headings_match_ratio=headings_ratio,
            anchor_match_ratio=anchor_ratio,
            exact_phrase_match=exact_phrase,
            freshness_score=freshness,
            pagerank_score=round(pagerank, 4),
            domain_boost=domain_boost,
            query_coverage_ratio=coverage_ratio,
            signals_summary=summary,
        )

        merged.append(
            RetrievedCandidate(
                document=base.document,
                domain_host=base.domain_host,
                score=rrf_score,
                explanation=explanation,
            )
        )

    merged.sort(key=lambda item: (-item.score, item.document.id))
    return merged
