"""Protected index management and embedding reindexing endpoints."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select

from app.api.dependencies import AdminAuthDep, ContainerDep, IndexAuthDep
from app.database.models import CrawlJob, Posting
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.schemas.api import (
    AuditLogEntrySchema,
    BackupResponseSchema,
    IndexRebuildResponseSchema,
    IndexVerifyResponseSchema,
    PageRankResponseSchema,
    ReindexEmbeddingsResponseSchema,
)
from app.services.audit import extract_actor_token, list_audit_events, record_audit_event

router = APIRouter(tags=["index"])


@router.get("/index/stats", response_model=IndexRebuildResponseSchema)
def get_index_stats(container: ContainerDep, _: IndexAuthDep) -> IndexRebuildResponseSchema:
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
def rebuild_index(
    request: Request, container: ContainerDep, _: IndexAuthDep
) -> IndexRebuildResponseSchema:
    """Rebuild custom inverted index and SQLite FTS5 from canonical documents (admin only)."""
    with container.db.session() as session:
        stats = container.index_manager.rebuild_all(session)
        fts5_count = container.fts_index.count_rows(session)
        record_audit_event(
            session,
            action="index_rebuild",
            target="index",
            actor_token=extract_actor_token(request.headers),
            detail=f"docs={stats.total_documents},vocab={stats.vocabulary_size}",
        )
    return IndexRebuildResponseSchema(
        total_documents=stats.total_documents,
        total_tokens=stats.total_tokens,
        avg_doc_length=round(stats.avg_doc_length, 4),
        vocabulary_size=stats.vocabulary_size,
        fts5_documents=fts5_count,
    )


@router.post("/index/verify", response_model=IndexVerifyResponseSchema)
def verify_index(container: ContainerDep, _: IndexAuthDep) -> IndexVerifyResponseSchema:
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
    request: Request,
    container: ContainerDep,
    _: IndexAuthDep,
    force: bool = Query(default=False),
) -> ReindexEmbeddingsResponseSchema:
    """Generate or rebuild document vectors for the active embedding model (admin only)."""
    try:
        with container.db.session() as session:
            report = container.embedding_generator.reindex_all(session, force=force)
            record_audit_event(
                session,
                action="embeddings_reindex",
                target=report.model_name,
                actor_token=extract_actor_token(request.headers),
                detail=f"processed={report.processed},cached={report.skipped_cached},force={force}",
            )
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


@router.post("/ranking/pagerank", response_model=PageRankResponseSchema)
def recompute_pagerank(
    request: Request, container: ContainerDep, _: IndexAuthDep
) -> PageRankResponseSchema:
    """Rebuild directed page link graph and recompute damped PageRank scores (admin only)."""
    with container.db.session() as session:
        report = rebuild_link_graph_and_pagerank(session)
        record_audit_event(
            session,
            action="pagerank_recompute",
            target="page_links",
            actor_token=extract_actor_token(request.headers),
            detail=f"docs={report.documents},edges={report.edges},converged={report.converged}",
        )
    return PageRankResponseSchema(
        documents=report.documents,
        edges=report.edges,
        iterations=report.iterations,
        converged=report.converged,
        max_raw_score=report.max_raw_score,
    )


@router.get("/metrics")
def prometheus_metrics(container: ContainerDep, _: AdminAuthDep) -> Response:
    """Expose non-PII operational telemetry in Prometheus text exposition format (admin only)."""
    with container.db.session() as session:
        stats = container.inverted_index.get_corpus_stats(session)
        fts5_count = container.fts_index.count_rows(session)
        postings_count = int(session.scalar(select(func.count()).select_from(Posting)) or 0)
        job_rows = session.execute(
            select(CrawlJob.status, func.count()).group_by(CrawlJob.status)
        ).all()
        crawl_jobs_by_status = {str(st): int(cnt) for st, cnt in job_rows}
    emb_status = container.model_manager.status()
    payload = container.metrics.render_prometheus(
        total_documents=stats.total_documents,
        fts5_documents=fts5_count,
        vocabulary_size=stats.vocabulary_size,
        postings_count=postings_count,
        embeddings_available=emb_status.enabled and emb_status.available,
        crawl_jobs_by_status=crawl_jobs_by_status,
    )
    return Response(
        content=payload,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.post("/index/backup", response_model=BackupResponseSchema)
def create_database_backup(
    request: Request, container: ContainerDep, _: AdminAuthDep
) -> BackupResponseSchema:
    """Create a consistent online SQLite backup using stdlib sqlite3.backup (admin only)."""
    db_url = container.settings.database_url
    prefix = "sqlite:///"
    if not db_url.startswith(prefix) or ":memory:" in db_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Online hot backup is only supported for file-backed SQLite databases.",
        )

    source_path = Path(db_url[len(prefix) :]).resolve()
    if not source_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source SQLite database file was not found.",
        )

    created_at = datetime.now(UTC)
    stamp = created_at.strftime("%Y%m%dT%H%M%SZ")
    filename = f"pse-backup-{stamp}-{secrets.token_hex(4)}.db"
    backup_dir = source_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target_path = (backup_dir / filename).resolve()
    if target_path.parent != backup_dir.resolve():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid backup target location.",
        )

    src_conn = sqlite3.connect(f"{source_path.as_uri()}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(target_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    digest = hashlib.sha256()
    with target_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65_536), b""):
            digest.update(chunk)

    with container.db.session() as session:
        record_audit_event(
            session,
            action="backup_create",
            target=filename,
            actor_token=extract_actor_token(request.headers),
            detail=f"size_bytes={target_path.stat().st_size}",
        )

    return BackupResponseSchema(
        filename=filename,
        size_bytes=target_path.stat().st_size,
        sha256=digest.hexdigest(),
        created_at=created_at,
    )


@router.get("/admin/audit", response_model=list[AuditLogEntrySchema])
def get_admin_audit_logs(
    container: ContainerDep,
    _: AdminAuthDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditLogEntrySchema]:
    """Return immutable administrative audit log entries newest-first (admin only)."""
    with container.db.session() as session:
        rows = list_audit_events(session, limit=limit)
    return [
        AuditLogEntrySchema(
            id=r.id,
            action=r.action,
            target=r.target,
            actor_fingerprint=r.actor_fingerprint,
            status=r.status,
            detail=r.detail,
            created_at=r.created_at,
        )
        for r in rows
    ]
