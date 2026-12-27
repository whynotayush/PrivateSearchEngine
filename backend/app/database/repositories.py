"""Repository pattern abstractions for database access."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import (
    ApplicationSettings,
    CrawlAttempt,
    CrawlJob,
    Document,
    Domain,
    IndexMetadata,
    SearchHistory,
    SearchQuery,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def escape_like(prefix: str) -> str:
    """Escape SQL LIKE wildcard characters so user prefixes match literally."""
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DomainRepository:
    """Data access methods for Domain entities."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_host(self, host: str) -> Domain | None:
        return self.session.scalar(select(Domain).where(Domain.host == host.lower()))

    def get_or_create(self, host: str) -> Domain:
        normalized = host.lower().strip()
        existing = self.get_by_host(normalized)
        if existing is not None:
            return existing
        domain = Domain(host=normalized)
        self.session.add(domain)
        self.session.flush()
        return domain

    def update_robots_cache(
        self,
        domain: Domain,
        robots_txt: str | None,
        crawl_delay_seconds: float | None,
    ) -> Domain:
        domain.robots_txt = robots_txt
        domain.robots_fetched_at = _utc_now()
        domain.crawl_delay_seconds = crawl_delay_seconds
        self.session.flush()
        return domain

    def list_domains(self, limit: int = 100) -> list[Domain]:
        stmt = select(Domain).order_by(Domain.doc_count.desc(), Domain.host.asc()).limit(limit)
        return list(self.session.scalars(stmt))


class DocumentRepository:
    """Data access methods for indexed web documents."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_id(self, document_id: int) -> Document | None:
        return self.session.get(Document, document_id)

    def get_by_normalized_url(self, normalized_url: str) -> Document | None:
        return self.session.scalar(
            select(Document).where(Document.normalized_url == normalized_url)
        )

    def find_by_content_hash(
        self, content_hash: str, *, owner_id: str | None = None
    ) -> Document | None:
        stmt = (
            select(Document)
            .where(Document.content_hash == content_hash, Document.is_duplicate_of_id.is_(None))
            .order_by(Document.id.asc())
        )
        if owner_id is None:
            stmt = stmt.where(Document.owner_id.is_(None))
        else:
            stmt = stmt.where(Document.owner_id == owner_id)
        return self.session.scalar(stmt)

    def list_canonical_simhashes(
        self,
        exclude_doc_id: int | None = None,
        *,
        owner_id: str | None = None,
        limit: int = 10_000,
    ) -> list[tuple[int, str]]:
        stmt = (
            select(Document.id, Document.simhash)
            .where(Document.is_duplicate_of_id.is_(None))
            .order_by(Document.id.desc())
            .limit(limit)
        )
        if owner_id is None:
            stmt = stmt.where(Document.owner_id.is_(None))
        else:
            stmt = stmt.where(Document.owner_id == owner_id)
        if exclude_doc_id is not None:
            stmt = stmt.where(Document.id != exclude_doc_id)
        return [(row[0], row[1]) for row in self.session.execute(stmt)]

    def count_documents(self, include_duplicates: bool = False) -> int:
        stmt = select(func.count(Document.id))
        if not include_duplicates:
            stmt = stmt.where(Document.is_duplicate_of_id.is_(None))
        return int(self.session.scalar(stmt) or 0)

    def list_documents(
        self, offset: int = 0, limit: int = 100, include_duplicates: bool = False
    ) -> list[Document]:
        stmt = select(Document)
        if not include_duplicates:
            stmt = stmt.where(Document.is_duplicate_of_id.is_(None))
        stmt = stmt.order_by(Document.id.asc()).offset(offset).limit(limit)
        return list(self.session.scalars(stmt))

    def upsert(self, document: Document) -> Document:
        self.session.add(document)
        self.session.flush()
        return document

    def delete_document(self, document: Document) -> None:
        domain_id = document.domain_id
        was_canonical = document.is_duplicate_of_id is None
        self.session.delete(document)
        if was_canonical and domain_id is not None:
            self.session.execute(
                update(Domain)
                .where(Domain.id == domain_id, Domain.doc_count > 0)
                .values(doc_count=Domain.doc_count - 1)
            )
        self.session.flush()


class CrawlJobRepository:
    """Data access methods for crawl jobs and individual URL crawl attempts."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_job(
        self,
        seed_urls: list[str],
        max_depth: int,
        max_pages: int,
        allowed_domains: list[str],
        blocked_domains: list[str],
        *,
        collection_id: int | None = None,
        source_id: int | None = None,
        owner_id: str | None = None,
        status: str = "pending",
    ) -> CrawlJob:
        job = CrawlJob(
            seed_urls_json=json.dumps(seed_urls),
            status=status,
            max_depth=max_depth,
            max_pages=max_pages,
            allowed_domains_json=json.dumps([d.lower() for d in allowed_domains]),
            blocked_domains_json=json.dumps([d.lower() for d in blocked_domains]),
            collection_id=collection_id,
            source_id=source_id,
            owner_id=owner_id,
        )
        self.session.add(job)
        self.session.flush()
        return job

    def get_job(self, job_id: int) -> CrawlJob | None:
        return self.session.get(CrawlJob, job_id)

    def list_jobs(
        self, limit: int = 50, offset: int = 0, *, owner_id: str | None = None
    ) -> list[CrawlJob]:
        stmt = select(CrawlJob).order_by(CrawlJob.id.desc()).offset(offset).limit(limit)
        if owner_id is not None:
            stmt = stmt.where(CrawlJob.owner_id == owner_id)
        return list(self.session.scalars(stmt))

    def list_attempts(self, job_id: int, limit: int = 200) -> list[CrawlAttempt]:
        stmt = (
            select(CrawlAttempt)
            .where(CrawlAttempt.crawl_job_id == job_id)
            .order_by(CrawlAttempt.id.asc())
            .limit(limit)
        )
        return list(self.session.scalars(stmt))

    def add_attempt(self, attempt: CrawlAttempt) -> CrawlAttempt:
        self.session.add(attempt)
        self.session.flush()
        return attempt

    def request_stop(self, job_id: int) -> CrawlJob | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job.status in {"completed", "completed_with_errors", "failed", "stopped", "cancelled"}:
            return job
        job.stop_requested = True
        if job.status in {"pending", "queued", "paused"}:
            job.status = "cancelled" if job.status == "paused" else "stopped"
            job.finished_at = _utc_now()
        else:
            job.status = "cancellation_requested"
        self.session.flush()
        return job

    def pause_job(self, job_id: int) -> CrawlJob | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job.status in {"pending", "queued", "running"}:
            job.paused = True
            job.status = "paused"
            self.session.flush()
        return job

    def resume_job(self, job_id: int) -> CrawlJob | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        if job.status == "paused":
            job.paused = False
            job.status = "queued"
            self.session.flush()
        return job


class SettingsRepository:
    """Data access methods for singleton ApplicationSettings."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_or_create(self, defaults: Settings) -> ApplicationSettings:
        record = self.session.get(ApplicationSettings, 1)
        if record is not None:
            return record
        record = ApplicationSettings(
            id=1,
            default_search_mode="hybrid" if defaults.embeddings_enabled else "keyword",
            default_page_size=10,
            max_page_size=50,
            bm25_k1=defaults.bm25_k1,
            bm25_b=defaults.bm25_b,
            rrf_k=defaults.rrf_k,
            keyword_weight=defaults.keyword_weight,
            semantic_weight=defaults.semantic_weight,
            freshness_weight=defaults.freshness_weight,
            pagerank_weight=defaults.pagerank_weight,
            anchor_weight=defaults.anchor_weight,
            reranker_mode=defaults.reranker_mode,
            reranker_top_k=defaults.reranker_top_k,
            safe_search_mode="moderate",
            history_retention_days=defaults.history_retention_days,
            store_search_history=defaults.store_search_history,
            offline_cache_enabled=defaults.offline_cache_enabled,
            federation_enabled=defaults.federation_enabled,
            clustering_enabled=defaults.default_clustering_enabled,
            prf_enabled=defaults.default_prf_enabled,
            allow_external_image_previews=defaults.allow_external_image_previews,
            otel_enabled=defaults.otel_enabled,
            embeddings_enabled=defaults.embeddings_enabled,
            embedding_model_name=defaults.embedding_model_name,
        )
        try:
            with self.session.begin_nested():
                self.session.add(record)
                self.session.flush()
        except IntegrityError:
            existing = self.session.get(ApplicationSettings, 1)
            if existing is not None:
                return existing
            raise
        return record


class HistoryRepository:
    """Data access methods for search query telemetry and user-controlled history."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def record_search(
        self,
        query_text: str,
        normalized_query: str,
        mode: str,
        result_count: int,
        duration_ms: float,
        filters: dict[str, object],
        store_history: bool,
        *,
        owner_id: str = "default",
        retention_days: int | None = None,
    ) -> None:
        if not store_history or (retention_days is not None and retention_days <= 0):
            return

        query_row = SearchQuery(
            query_text=query_text,
            normalized_query=normalized_query,
            mode=mode,
            result_count=result_count,
            duration_ms=duration_ms,
            filters_json=json.dumps(filters, sort_keys=True),
            owner_id=owner_id,
        )
        self.session.add(query_row)
        self.session.flush()

        if query_text.strip():
            history_row = SearchHistory(
                query_id=query_row.id,
                query_text=query_text,
                normalized_query=normalized_query,
                mode=mode,
                result_count=result_count,
                owner_id=owner_id,
            )
            self.session.add(history_row)
            self.session.flush()

    def list_recent(self, limit: int = 20, *, owner_id: str = "default") -> list[SearchHistory]:
        stmt = (
            select(SearchHistory)
            .where(SearchHistory.owner_id == owner_id)
            .order_by(SearchHistory.id.desc())
            .limit(limit)
        )
        return list(self.session.scalars(stmt))

    def suggest_from_history(
        self,
        prefix: str,
        limit: int = 5,
        *,
        owner_id: str = "default",
        retention_days: int | None = None,
    ) -> list[str]:
        if retention_days is not None:
            self.purge_older_than(retention_days, owner_id=owner_id)
            if retention_days <= 0:
                return []
        cleaned = prefix.strip().lower()
        if not cleaned:
            return []
        escaped = escape_like(cleaned)
        stmt = (
            select(SearchHistory.query_text)
            .where(
                SearchHistory.owner_id == owner_id,
                SearchHistory.normalized_query.like(f"{escaped}%", escape="\\"),
            )
            .order_by(SearchHistory.id.desc())
            .limit(limit * 3)
        )
        seen: set[str] = set()
        results: list[str] = []
        for item in self.session.scalars(stmt):
            key = item.strip().lower()
            if key and key not in seen:
                seen.add(key)
                results.append(item.strip())
                if len(results) >= limit:
                    break
        return results

    def clear_all(self, *, owner_id: str | None = None) -> int:
        if owner_id is not None:
            res = self.session.execute(
                delete(SearchHistory).where(SearchHistory.owner_id == owner_id)
            )
            self.session.execute(delete(SearchQuery).where(SearchQuery.owner_id == owner_id))
        else:
            res = self.session.execute(delete(SearchHistory))
            self.session.execute(delete(SearchQuery))
        self.session.flush()
        return int(res.rowcount or 0) if isinstance(res, CursorResult) else 0

    def purge_older_than(self, retention_days: int, *, owner_id: str | None = None) -> int:
        if retention_days <= 0:
            return self.clear_all(owner_id=owner_id)
        cutoff = _utc_now() - timedelta(days=retention_days)
        hist_stmt = delete(SearchHistory).where(SearchHistory.created_at < cutoff)
        query_stmt = delete(SearchQuery).where(SearchQuery.created_at < cutoff)
        if owner_id is not None:
            hist_stmt = hist_stmt.where(SearchHistory.owner_id == owner_id)
            query_stmt = query_stmt.where(SearchQuery.owner_id == owner_id)
        res = self.session.execute(hist_stmt)
        self.session.execute(query_stmt)
        self.session.flush()
        return int(res.rowcount or 0) if isinstance(res, CursorResult) else 0


class IndexMetadataRepository:
    """Key-value persistence for index statistics and model state."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_value(self, key: str, default: object = None) -> object:
        row = self.session.get(IndexMetadata, key)
        if row is None:
            return default
        return json.loads(row.value_json)

    def set_value(self, key: str, value: object) -> None:
        row = self.session.get(IndexMetadata, key)
        encoded = json.dumps(value)
        if row is None:
            row = IndexMetadata(key=key, value_json=encoded)
            self.session.add(row)
        else:
            row.value_json = encoded
        self.session.flush()

    def get_all(self) -> dict[str, object]:
        rows = self.session.scalars(select(IndexMetadata))
        return {row.key: json.loads(row.value_json) for row in rows}

    def get_corpus_revision(self) -> int:
        raw = self.get_value("corpus_revision", 1)
        try:
            return int(raw) if isinstance(raw, (int, str, float)) else 1
        except (TypeError, ValueError):
            return 1

    def bump_corpus_revision(self) -> int:
        next_rev = self.get_corpus_revision() + 1
        self.set_value("corpus_revision", next_rev)
        return next_rev
