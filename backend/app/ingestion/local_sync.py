"""Shared safe local-directory ingestion helper reused by HTTP API and scheduler daemon."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import func, select

from app.database.models import ContentSource, Document
from app.ingestion.doc_parsers import (
    SUPPORTED_EXTENSIONS,
    DocumentIngestionError,
    parse_local_document,
    safe_resolve_within_roots,
)
from app.services.container import AppContainer

logger = logging.getLogger(__name__)


def _read_bounded_bytes(path: Path, max_bytes: int) -> bytes:
    """Check file size via stat and stream up to max_bytes + 1 to prevent OOM."""
    stat_size = path.stat().st_size
    if stat_size > max_bytes:
        raise DocumentIngestionError(f"File exceeds maximum size limit ({max_bytes} bytes).")
    chunks: list[bytes] = []
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise DocumentIngestionError(
                    f"File exceeds maximum size limit ({max_bytes} bytes)."
                )
            chunks.append(chunk)
    return b"".join(chunks)


def ingest_local_dir_sync(
    container: AppContainer,
    *,
    directory_path: str,
    recursive: bool = True,
    max_files: int = 100,
    collection_id: int | None = None,
    source_id: int | None = None,
    owner_id: str | None = None,
) -> tuple[int, int, int, list[str]]:
    """Safely ingest supported files from a configured PSE_LOCAL_INGEST_DIRS directory.

    Uses stable relative-path URL keys so editing and re-syncing a file updates the existing
    Document row rather than leaving stale duplicates indexed.
    Returns ``(ingested_count, skipped_count, failed_count, errors)``.
    """
    allowed_roots = container.settings.local_ingest_dirs
    if not allowed_roots:
        raise DocumentIngestionError(
            "Local directory ingestion is disabled (PSE_LOCAL_INGEST_DIRS is empty)."
        )
    target = Path(directory_path).expanduser().resolve(strict=True)
    if not target.is_dir():
        raise DocumentIngestionError("Target directory does not exist.")
    if not any(target.is_relative_to(Path(r).expanduser().resolve()) for r in allowed_roots):
        raise DocumentIngestionError("Directory escapes configured PSE_LOCAL_INGEST_DIRS.")

    candidates = sorted(target.rglob("*") if recursive else target.iterdir())
    ingested = 0
    skipped = 0
    failed = 0
    errors: list[str] = []
    max_bytes = container.settings.max_upload_bytes
    emb_status = container.model_manager.status()

    for entry in candidates:
        if ingested + failed >= max_files:
            break
        if not entry.is_file() or entry.suffix.lower() not in SUPPORTED_EXTENSIONS:
            skipped += 1
            continue
        try:
            safe_file = safe_resolve_within_roots(entry, allowed_roots)
            data = _read_bounded_bytes(safe_file, max_bytes)
            rel_posix = safe_file.relative_to(target).as_posix()
            # Stable URL key (no content hash prefix) so updates replace old version cleanly.
            encoded_rel = quote(f"{target.name}/{rel_posix}", safe="/")
            doc_data = parse_local_document(
                filename=safe_file.name,
                data=data,
                source_url=f"https://local.invalid/dir/{encoded_rel}",
                max_bytes=max_bytes,
            )
            with container.ingest_lock, container.db.session() as session:
                doc = container.document_indexer.index_parsed_page(
                    session,
                    doc_data.parsed_page,
                    doc_type=doc_data.doc_type,
                    source_id=source_id,
                    collection_id=collection_id,
                    file_type=doc_data.file_type,
                    programming_lang=doc_data.programming_lang,
                    owner_id=owner_id,
                )
                if (
                    emb_status.enabled
                    and emb_status.available
                    and container.embedding_generator.ensure_document_embedding(session, doc)
                ):
                    container.vector_store.invalidate_cache()
            ingested += 1
        except Exception as exc:
            failed += 1
            if len(errors) < 10:
                errors.append(f"{entry.name}: {exc}")

    if source_id is not None:
        with container.db.session() as session:
            src = session.get(ContentSource, source_id)
            if src is not None:
                src.doc_count = int(
                    session.scalar(
                        select(func.count(Document.id)).where(
                            Document.source_id == source_id,
                            Document.is_duplicate_of_id.is_(None),
                        )
                    )
                    or 0
                )
                src.last_synced_at = datetime.now(UTC)
                src.status = "idle" if failed == 0 else "completed_with_errors"
                src.last_error = errors[0][:500] if errors else None
    if ingested:
        container.bump_corpus_revision()
    return ingested, skipped, failed, errors
