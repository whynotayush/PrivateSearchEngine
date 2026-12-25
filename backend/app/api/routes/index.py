"""Protected index management and embedding reindexing endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.api.dependencies import AdminAuthDep, ContainerDep
from app.schemas.api import (
    IndexRebuildResponseSchema,
    IndexVerifyResponseSchema,
    ReindexEmbeddingsResponseSchema,
)

router = APIRouter(tags=["index"])


@router.get("/index/stats", response_model=IndexRebuildResponseSchema)
def get_index_stats(container: ContainerDep, _: AdminAuthDep) -> IndexRebuildResponseSchema:
    """Return detailed inverted index and FTS5 statistics (admin only)."""
    with container.db.session() as session:
        stats = container.inverted_index.get_corpus_stats(session)
        fts5_count = container.fts_index.count_rows(session)
    return IndexRebuildResponseSchema(
        total_documents=stats.total_documents,
        total_tokens=stats.total_tokens,
        avg_doc_length=round(stats.avg_doc_length, 4),
        vocabulary_size=stats.vocabulary_size,
        fts5_documents=fts5_count,
    )


@router.post("/index/rebuild", response_model=IndexRebuildResponseSchema)
def rebuild_index(container: ContainerDep, _: AdminAuthDep) -> IndexRebuildResponseSchema:
    """Rebuild custom inverted index and SQLite FTS5 from canonical documents (admin only)."""
    with container.db.session() as session:
        stats = container.index_manager.rebuild_all(session)
        fts5_count = container.fts_index.count_rows(session)
    return IndexRebuildResponseSchema(
        total_documents=stats.total_documents,
        total_tokens=stats.total_tokens,
        avg_doc_length=round(stats.avg_doc_length, 4),
        vocabulary_size=stats.vocabulary_size,
        fts5_documents=fts5_count,
    )


@router.post("/index/verify", response_model=IndexVerifyResponseSchema)
def verify_index(container: ContainerDep, _: AdminAuthDep) -> IndexVerifyResponseSchema:
    """Verify inverted index invariants and FTS5 parity (admin only)."""
    with container.db.session() as session:
        report, fts5_count = container.index_manager.verify_integrity(session)
    return IndexVerifyResponseSchema(
        ok=report.ok,
        total_documents=report.total_documents,
        metadata_documents=report.metadata_documents,
        avg_doc_length=round(report.avg_doc_length, 4),
        metadata_avg_doc_length=round(report.metadata_avg_doc_length, 4),
        vocabulary_terms=report.vocabulary_terms,
        postings_count=report.postings_count,
        fts5_documents=fts5_count,
        issues=list(report.issues),
    )


@router.post("/embeddings/reindex", response_model=ReindexEmbeddingsResponseSchema)
def reindex_embeddings(
    container: ContainerDep,
    _: AdminAuthDep,
    force: bool = Query(default=False),
) -> ReindexEmbeddingsResponseSchema:
    """Generate or rebuild document vectors for the active embedding model (admin only)."""
    try:
        with container.db.session() as session:
            report = container.embedding_generator.reindex_all(session, force=force)
        container.vector_store.invalidate_cache()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return ReindexEmbeddingsResponseSchema(
        processed=report.processed,
        skipped_cached=report.skipped_cached,
        total_vectors=report.total_vectors,
        model_name=report.model_name,
        model_version=report.model_version,
    )
