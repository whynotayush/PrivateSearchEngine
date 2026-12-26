"""Protected index management, embedding reindexing, backups, verify, and staged restore."""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select

from app.api.dependencies import AdminAuthDep, ContainerDep, IndexAuthDep
from app.database.models import BackupRecord, CrawlJob, Posting
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.schemas.api import (
    AuditLogEntrySchema,
    BackupResponseSchema,
    BackupRestoreRequestSchema,
    BackupRestoreResponseSchema,
    BackupVerifyRequestSchema,
    IndexRebuildResponseSchema,
    IndexVerifyResponseSchema,
    PageRankResponseSchema,
    ReindexEmbeddingsResponseSchema,
)
from app.services.audit import extract_actor_token, list_audit_events, record_audit_event

router = APIRouter(tags=["index"])


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65_536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_backup_dir(database_url: str) -> tuple[Path, Path]:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix) or ":memory:" in database_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Online hot backup/restore is only supported for file-backed SQLite databases.",
        )
    source_path = Path(database_url[len(prefix) :]).resolve()
    backup_dir = (source_path.parent / "backups").resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    return source_path, backup_dir


def _check_sqlite_integrity(path: Path) -> tuple[bool, str]:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        row = conn.execute("PRAGMA integrity_check;").fetchone()
        result = str(row[0]) if row else "unknown"
        return result.lower() == "ok", result
    except sqlite3.Error as exc:
        return False, str(exc)
    finally:
        conn.close()


@router.get("/index/stats", response_model=IndexRebuildResponseSchema)
def get_index_stats(container: ContainerDep, _: IndexAuthDep) -> IndexRebuildResponseSchema:
    """Return detailed inverted index and full-text backend statistics."""
    with container.db.session() as session:
        stats = container.inverted_index.get_corpus_stats(session)
        fts5_count = container.ft_backend.count_rows(session)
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
    """Rebuild custom inverted index and full-text backend from canonical documents."""
    with container.ingest_lock, container.db.session() as session:
        stats = container.index_manager.rebuild_all(session)
        fts5_count = container.ft_backend.count_rows(session)
        record_audit_event(
            session,
            action="index_rebuild",
            target="index",
            actor_token=extract_actor_token(request.headers),
            detail=f"docs={stats.total_documents},vocab={stats.vocabulary_size}",
        )
    container.bump_corpus_revision()
    return IndexRebuildResponseSchema(
        total_documents=stats.total_documents,
        total_tokens=stats.total_tokens,
        avg_doc_length=round(stats.avg_doc_length, 4),
        vocabulary_size=stats.vocabulary_size,
        fts5_documents=fts5_count,
    )


@router.post("/index/verify", response_model=IndexVerifyResponseSchema)
def verify_index(container: ContainerDep, _: IndexAuthDep) -> IndexVerifyResponseSchema:
    """Verify inverted index invariants and full-text backend parity."""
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
    """Generate or rebuild document vectors for the active embedding model."""
    try:
        with container.ingest_lock, container.db.session() as session:
            report = container.embedding_generator.reindex_all(session, force=force)
            record_audit_event(
                session,
                action="embeddings_reindex",
                target=report.model_name,
                actor_token=extract_actor_token(request.headers),
                detail=f"processed={report.processed},cached={report.skipped_cached},force={force}",
            )
        container.vector_store.invalidate_cache()
        container.bump_corpus_revision()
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
    """Rebuild directed page link graph and recompute damped PageRank scores."""
    with container.ingest_lock, container.db.session() as session:
        report = rebuild_link_graph_and_pagerank(session)
        record_audit_event(
            session,
            action="pagerank_recompute",
            target="page_links",
            actor_token=extract_actor_token(request.headers),
            detail=f"docs={report.documents},edges={report.edges},converged={report.converged}",
        )
    container.bump_corpus_revision()
    return PageRankResponseSchema(
        documents=report.documents,
        edges=report.edges,
        iterations=report.iterations,
        converged=report.converged,
        max_raw_score=report.max_raw_score,
    )


@router.get("/metrics")
def prometheus_metrics(container: ContainerDep, _: AdminAuthDep) -> Response:
    """Expose non-PII operational telemetry in Prometheus text exposition format."""
    with container.db.session() as session:
        stats = container.inverted_index.get_corpus_stats(session)
        fts5_count = container.ft_backend.count_rows(session)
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
    """Create a verified, permission-hardened online SQLite backup with retention pruning."""
    source_path, backup_dir = _sqlite_backup_dir(container.settings.database_url)
    if not source_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source SQLite database file was not found.",
        )

    created_at = datetime.now(UTC)
    stamp = created_at.strftime("%Y%m%dT%H%M%SZ")
    filename = f"pse-backup-{stamp}-{secrets.token_hex(4)}.db"
    target_path = (backup_dir / filename).resolve()
    if target_path.parent != backup_dir:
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

    with contextlib.suppress(OSError):
        os.chmod(target_path, 0o600)

    integrity_ok, integrity_note = _check_sqlite_integrity(target_path)
    sha256_hex = _sha256_file(target_path)
    size_bytes = target_path.stat().st_size

    with container.db.session() as session:
        session.add(
            BackupRecord(
                filename=filename,
                size_bytes=size_bytes,
                sha256=sha256_hex,
                verified=integrity_ok,
                backend="sqlite",
                created_at=created_at,
            )
        )
        # Retention pruning keeping newest max_backup_keep records/files
        keep = max(1, container.settings.max_backup_keep)
        old_records = list(
            session.scalars(
                select(BackupRecord).order_by(
                    BackupRecord.created_at.desc(), BackupRecord.id.desc()
                )
            )
        )[keep:]
        for old in old_records:
            candidate = (backup_dir / old.filename).resolve()
            if candidate.parent == backup_dir and candidate.exists():
                candidate.unlink(missing_ok=True)
            session.delete(old)
        record_audit_event(
            session,
            action="backup_create",
            target=filename,
            actor_token=extract_actor_token(request.headers),
            status="ok" if integrity_ok else "warning",
            detail=f"size_bytes={size_bytes},integrity={integrity_note[:100]}",
        )

    return BackupResponseSchema(
        filename=filename,
        size_bytes=size_bytes,
        sha256=sha256_hex,
        verified=integrity_ok,
        integrity_note=integrity_note,
        created_at=created_at,
    )


@router.get("/index/backups", response_model=list[BackupResponseSchema])
def list_database_backups(
    container: ContainerDep,
    _: AdminAuthDep,
) -> list[BackupResponseSchema]:
    """List persisted backup metadata newest-first."""
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(BackupRecord)
                .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
                .limit(100)
            )
        )
    return [
        BackupResponseSchema(
            filename=r.filename,
            size_bytes=r.size_bytes,
            sha256=r.sha256,
            verified=bool(r.verified),
            integrity_note="verified" if r.verified else "unverified",
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/index/backups/verify", response_model=BackupResponseSchema)
def verify_database_backup(
    payload: BackupVerifyRequestSchema,
    container: ContainerDep,
    _: AdminAuthDep,
) -> BackupResponseSchema:
    """Verify SHA-256 checksum and SQLite PRAGMA integrity_check for a backup file."""
    _source_path, backup_dir = _sqlite_backup_dir(container.settings.database_url)
    safe_name = Path(payload.filename).name
    target = (backup_dir / safe_name).resolve()
    if target.parent != backup_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="Backup file not found.")

    actual_sha = _sha256_file(target)
    integrity_ok, integrity_note = _check_sqlite_integrity(target)
    with container.db.session() as session:
        record = session.scalar(select(BackupRecord).where(BackupRecord.filename == safe_name))
        if record is not None:
            sha_matches = record.sha256 == actual_sha
            verified = integrity_ok and sha_matches
            note = integrity_note if sha_matches else "sha256_mismatch"
            record.verified = verified
            created_at = record.created_at
        else:
            verified = integrity_ok
            note = integrity_note
            created_at = datetime.now(UTC)
    return BackupResponseSchema(
        filename=safe_name,
        size_bytes=target.stat().st_size,
        sha256=actual_sha,
        verified=verified,
        integrity_note=note,
        created_at=created_at,
    )


@router.post("/index/restore", response_model=BackupRestoreResponseSchema)
def stage_database_restore(
    payload: BackupRestoreRequestSchema,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> BackupRestoreResponseSchema:
    """Safely verify and stage a restore candidate without overwriting the live DB."""
    _source_path, backup_dir = _sqlite_backup_dir(container.settings.database_url)
    safe_name = Path(payload.filename).name
    expected_token = f"RESTORE:{safe_name}"
    if payload.confirmation_token != expected_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Explicit confirmation required: pass confirmation_token='{expected_token}'.",
        )
    source = (backup_dir / safe_name).resolve()
    if source.parent != backup_dir or not source.is_file():
        raise HTTPException(status_code=404, detail="Backup file not found.")

    actual_sha = _sha256_file(source)
    integrity_ok, integrity_note = _check_sqlite_integrity(source)
    if not integrity_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Backup failed integrity check: {integrity_note}",
        )

    staged = (backup_dir / f"{safe_name}.staged").resolve()
    if staged.parent != backup_dir:
        raise HTTPException(status_code=400, detail="Invalid staged restore path.")
    shutil.copy2(source, staged)
    with contextlib.suppress(OSError):
        os.chmod(staged, 0o600)

    with container.db.session() as session:
        record_audit_event(
            session,
            action="backup_restore_stage",
            target=safe_name,
            actor_token=extract_actor_token(request.headers),
            detail=f"staged={staged.name},sha256={actual_sha[:16]}",
        )

    return BackupRestoreResponseSchema(
        staged_path=staged.name,
        source_filename=safe_name,
        sha256=actual_sha,
        integrity_ok=True,
        message=(
            "Verified backup staged cleanly without overwriting the active database. "
            "Stop the server, replace the DB file with the staged copy, and run index rebuild."
        ),
    )


@router.get("/admin/audit", response_model=list[AuditLogEntrySchema])
def get_admin_audit_logs(
    container: ContainerDep,
    _: AdminAuthDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AuditLogEntrySchema]:
    """Return immutable administrative audit log entries newest-first."""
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
