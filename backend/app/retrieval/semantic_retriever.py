"""Semantic retriever built over ModelManager and VectorStore."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.database.backends import FullTextBackend, PostgresFullTextBackend
from app.embeddings.model_manager import ModelManager
from app.embeddings.vector_store import VectorStore
from app.ranking.explanations import RankingExplanation, summarize_signals
from app.ranking.freshness import compute_freshness_score
from app.ranking.ranking_engine import RankingEngine
from app.retrieval.keyword_retriever import (
    RetrievedCandidate,
    SearchFilters,
    load_filtered_documents,
)


class SemanticRetriever:
    """Optional cosine-similarity vector retriever with pgvector & NumPy backends."""

    def __init__(
        self,
        *,
        model_manager: ModelManager,
        vector_store: VectorStore,
        ranking_engine: RankingEngine,
        ft_backend: FullTextBackend | None = None,
    ) -> None:
        self.model_manager = model_manager
        self.vector_store = vector_store
        self.ranking_engine = ranking_engine
        self.ft_backend = ft_backend

    def retrieve(
        self,
        session: Session,
        raw_query: str,
        filters: SearchFilters,
        *,
        top_k: int = 100,
    ) -> list[RetrievedCandidate]:
        """Retrieve semantically similar documents when embeddings are enabled & available."""
        cleaned = raw_query.strip()
        if not cleaned:
            return []
        status = self.model_manager.status()
        if not status.enabled or not status.available:
            return []

        query_vec = self.model_manager.provider.embed_texts([cleaned])[0]
        candidate_ids: set[int] | None = None
        if isinstance(self.ft_backend, PostgresFullTextBackend):
            try:
                with session.begin_nested():
                    pg_hits = self.ft_backend.pgvector_store.search_similar(
                        session,
                        query_vector=query_vec.tolist(),
                        model_name=status.model_name,
                        model_version=status.model_version,
                        top_k=max(top_k * 2, 100),
                    )
                if pg_hits:
                    candidate_ids = {doc_id for doc_id, _sim in pg_hits}
            except Exception:
                candidate_ids = None

        filtered_docs = load_filtered_documents(
            session, doc_ids=candidate_ids, filters=filters, include_main_text=False
        )
        if not filtered_docs:
            return []

        matches = self.vector_store.search_similar(
            session,
            query_vector=query_vec,
            model_name=status.model_name,
            model_version=status.model_version,
            candidate_doc_ids=set(filtered_docs.keys()),
            top_k=top_k,
            min_similarity=0.05,
        )

        now_utc = datetime.now(UTC)
        results: list[RetrievedCandidate] = []
        for hit in matches:
            doc_pair = filtered_docs.get(hit.document_id)
            if doc_pair is None:
                continue
            doc, host = doc_pair
            freshness = compute_freshness_score(doc.published_at, doc.crawled_at, now=now_utc)
            summary = summarize_signals(
                mode="semantic",
                bm25_score=0.0,
                semantic_similarity=hit.similarity,
                rrf_keyword_rank=None,
                rrf_semantic_rank=None,
                title_match_ratio=0.0,
                exact_phrase_match=False,
                freshness_score=freshness,
                domain_boost=0.0,
                query_coverage_ratio=0.0,
            )
            explanation = RankingExplanation(
                mode="semantic",
                final_score=hit.similarity,
                bm25_score=0.0,
                bm25_k1=self.ranking_engine.weights.bm25_k1,
                bm25_b=self.ranking_engine.weights.bm25_b,
                semantic_similarity=hit.similarity,
                freshness_score=freshness,
                signals_summary=summary,
            )
            results.append(
                RetrievedCandidate(
                    document=doc,
                    domain_host=host,
                    score=hit.similarity,
                    explanation=explanation,
                )
            )
        return results
