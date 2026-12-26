"""Workspace routes: Collections, Sources, Local Ingest, Saved Searches, Bookmarks, Sessions."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import ContainerDep, CrawlAuthDep, IndexAuthDep, ReadAuthDep
from app.database.models import (
    Bookmark,
    Collection,
    ContentSource,
    CrawlJob,
    Document,
    SavedSearch,
    SearchSession,
)
from app.database.repositories import CrawlJobRepository
from app.ingestion.doc_parsers import (
    SUPPORTED_EXTENSIONS,
    DocumentIngestionError,
    compute_bytes_sha256,
    parse_local_document,
    safe_resolve_within_roots,
)
from app.security.auth import AuthPrincipal
from app.security.network_safety import UnsafeTargetError, validate_url_target
from app.services.audit import extract_actor_token, record_audit_event
from app.worker import enqueue_crawl_job_task


def ensure_collection_access(
    session: Session, collection_id: int, principal: AuthPrincipal, deployment_mode: str
) -> Collection:
    row = session.get(Collection, collection_id)
    if row is None or not _can_access(row.owner_id, principal, deployment_mode):
        raise HTTPException(status_code=404, detail="Collection not found.")
    return row


router = APIRouter(tags=["workspace"])

SourceType = Literal["web", "sitemap", "rss", "atom", "url", "bookmarks", "local_dir", "upload"]


class CollectionCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    is_public: bool = False
    retention_days: int = Field(default=0, ge=0, le=3650)


class CollectionUpdateSchema(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    is_public: bool | None = None
    retention_days: int | None = Field(default=None, ge=0, le=3650)


class CollectionSchema(BaseModel):
    id: int
    name: str
    description: str
    owner_id: str
    is_public: bool
    retention_days: int
    document_count: int = 0
    source_count: int = 0
    created_at: datetime


class ContentSourceCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    source_type: SourceType
    locator: str = Field(..., min_length=1, max_length=2048)
    collection_id: int | None = Field(default=None, ge=1)
    allowed_domains: list[str] = Field(default_factory=list, max_length=50)
    enabled: bool = True
    schedule_minutes: int = Field(default=0, ge=0, le=43200)


class ContentSourceSchema(BaseModel):
    id: int
    name: str
    source_type: str
    locator: str
    collection_id: int | None = None
    allowed_domains: list[str]
    enabled: bool
    schedule_minutes: int
    last_synced_at: datetime | None = None
    last_error: str | None = None
    doc_count: int
    status: str
    owner_id: str
    created_at: datetime


class LocalDirIngestSchema(BaseModel):
    directory_path: str = Field(..., min_length=1, max_length=1024)
    collection_id: int | None = Field(default=None, ge=1)
    source_id: int | None = Field(default=None, ge=1)
    recursive: bool = False
    max_files: int = Field(default=25, ge=1, le=200)


class IngestResultSchema(BaseModel):
    indexed_count: int
    document_ids: list[int]
    skipped: list[str] = Field(default_factory=list)


class SavedSearchCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    query_text: str = Field(..., min_length=1, max_length=512)
    mode: Literal["keyword", "semantic", "hybrid"] = "keyword"
    filters: dict[str, object] = Field(default_factory=dict)
    collection_id: int | None = Field(default=None, ge=1)


class SavedSearchSchema(BaseModel):
    id: int
    name: str
    query_text: str
    mode: str
    filters: dict[str, object]
    collection_id: int | None = None
    owner_id: str
    created_at: datetime


class BookmarkCreateSchema(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    title: str = Field(default="", max_length=1024)
    notes: str = Field(default="", max_length=4000)
    document_id: int | None = Field(default=None, ge=1)
    collection_id: int | None = Field(default=None, ge=1)


class BookmarkSchema(BaseModel):
    id: int
    document_id: int | None = None
    url: str
    title: str
    notes: str
    collection_id: int | None = None
    owner_id: str
    created_at: datetime


class SessionCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=1000)
    queries: list[str] = Field(default_factory=list, max_length=100)


class SessionUpdateSchema(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1000)
    queries: list[str] | None = Field(default=None, max_length=100)


class SessionSchema(BaseModel):
    id: int
    name: str
    description: str
    queries: list[str]
    owner_id: str
    created_at: datetime


def _tenant_owner(principal: AuthPrincipal, deployment_mode: str) -> str:
    return principal.owner_id if deployment_mode == "multi_user" else "default"


def _can_access(row_owner: str, principal: AuthPrincipal, deployment_mode: str) -> bool:
    if deployment_mode != "multi_user":
        return True
    return row_owner == principal.owner_id or "admin" in principal.scopes


def _is_valid_http_or_local_uri(url: str) -> bool:
    return url.startswith(("http://", "https://"))


# --- Collections ---


@router.get("/collections", response_model=list[CollectionSchema])
def list_collections(container: ContainerDep, principal: ReadAuthDep) -> list[CollectionSchema]:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        stmt = select(Collection).order_by(Collection.id.desc())
        if mode == "multi_user" and "admin" not in principal.scopes:
            stmt = stmt.where(
                (Collection.owner_id == principal.owner_id) | (Collection.is_public.is_(True))
            )
        rows = list(session.scalars(stmt))
        doc_counts = dict(
            session.execute(
                select(Document.collection_id, func.count())
                .where(Document.collection_id.is_not(None), Document.is_duplicate_of_id.is_(None))
                .group_by(Document.collection_id)
            ).all()
        )
        src_counts = dict(
            session.execute(
                select(ContentSource.collection_id, func.count())
                .where(ContentSource.collection_id.is_not(None))
                .group_by(ContentSource.collection_id)
            ).all()
        )
    return [
        CollectionSchema(
            id=r.id,
            name=r.name,
            description=r.description,
            owner_id=r.owner_id,
            is_public=bool(r.is_public),
            retention_days=r.retention_days,
            document_count=int(doc_counts.get(r.id, 0)),
            source_count=int(src_counts.get(r.id, 0)),
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/collections", response_model=CollectionSchema, status_code=status.HTTP_201_CREATED)
def create_collection(
    payload: CollectionCreateSchema,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> CollectionSchema:
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        row = Collection(
            name=payload.name.strip(),
            description=payload.description.strip(),
            owner_id=owner_id,
            is_public=payload.is_public,
            retention_days=payload.retention_days,
        )
        session.add(row)
        session.flush()
        return CollectionSchema(
            id=row.id,
            name=row.name,
            description=row.description,
            owner_id=row.owner_id,
            is_public=bool(row.is_public),
            retention_days=row.retention_days,
            document_count=0,
            source_count=0,
            created_at=row.created_at,
        )


@router.put("/collections/{collection_id}", response_model=CollectionSchema)
def update_collection(
    collection_id: int,
    payload: CollectionUpdateSchema,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> CollectionSchema:
    with container.db.session() as session:
        row = ensure_collection_access(
            session, collection_id, principal, container.settings.deployment_mode
        )
        if payload.name is not None:
            row.name = payload.name.strip()
        if payload.description is not None:
            row.description = payload.description.strip()
        if payload.is_public is not None:
            row.is_public = payload.is_public
        if payload.retention_days is not None:
            row.retention_days = payload.retention_days
        session.flush()
        doc_count = int(
            session.scalar(
                select(func.count(Document.id)).where(
                    Document.collection_id == row.id, Document.is_duplicate_of_id.is_(None)
                )
            )
            or 0
        )
        src_count = int(
            session.scalar(
                select(func.count(ContentSource.id)).where(ContentSource.collection_id == row.id)
            )
            or 0
        )
        return CollectionSchema(
            id=row.id,
            name=row.name,
            description=row.description,
            owner_id=row.owner_id,
            is_public=bool(row.is_public),
            retention_days=row.retention_days,
            document_count=doc_count,
            source_count=src_count,
            created_at=row.created_at,
        )


@router.delete("/collections/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_collection(
    collection_id: int,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> None:
    with container.db.session() as session:
        row = ensure_collection_access(
            session, collection_id, principal, container.settings.deployment_mode
        )
        session.delete(row)
    container.bump_corpus_revision()


# --- Content Sources ---


@router.get("/sources", response_model=list[ContentSourceSchema])
def list_sources(container: ContainerDep, principal: ReadAuthDep) -> list[ContentSourceSchema]:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        stmt = select(ContentSource).order_by(ContentSource.id.desc())
        if mode == "multi_user" and "admin" not in principal.scopes:
            stmt = stmt.where(ContentSource.owner_id == principal.owner_id)
        rows = list(session.scalars(stmt))
    return [
        ContentSourceSchema(
            id=r.id,
            name=r.name,
            source_type=r.source_type,
            locator=r.locator,
            collection_id=r.collection_id,
            allowed_domains=json.loads(r.allowed_domains_json or "[]"),
            enabled=bool(r.enabled),
            schedule_minutes=r.schedule_minutes,
            last_synced_at=r.last_synced_at,
            last_error=r.last_error,
            doc_count=r.doc_count,
            status=r.status,
            owner_id=r.owner_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/sources", response_model=ContentSourceSchema, status_code=status.HTTP_201_CREATED)
def create_source(
    payload: ContentSourceCreateSchema,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> ContentSourceSchema:
    mode = container.settings.deployment_mode
    owner_id = _tenant_owner(principal, mode)
    locator = payload.locator.strip()
    if payload.source_type in {"web", "sitemap", "rss", "atom", "url"}:
        try:
            validate_url_target(
                locator,
                allow_loopback=container.settings.crawler_allow_loopback_in_tests,
                resolver=container.crawler_resolver,
            )
        except UnsafeTargetError as exc:
            raise HTTPException(status_code=400, detail=f"Unsafe source URL: {exc}") from exc
    elif payload.source_type == "local_dir":
        roots = container.settings.local_ingest_dirs
        if not roots:
            raise HTTPException(
                status_code=400,
                detail="local_dir sources require PSE_LOCAL_INGEST_DIRS to be configured.",
            )
        resolved = Path(locator).expanduser().resolve()
        if not any(resolved.is_relative_to(Path(r).expanduser().resolve()) for r in roots):
            raise HTTPException(
                status_code=400,
                detail="Directory escapes configured PSE_LOCAL_INGEST_DIRS boundaries.",
            )
        locator = str(resolved)

    with container.db.session() as session:
        if payload.collection_id is not None:
            ensure_collection_access(session, payload.collection_id, principal, mode)
        row = ContentSource(
            name=payload.name.strip(),
            source_type=payload.source_type,
            locator=locator,
            collection_id=payload.collection_id,
            allowed_domains_json=json.dumps([d.lower().strip() for d in payload.allowed_domains]),
            enabled=payload.enabled,
            schedule_minutes=payload.schedule_minutes,
            owner_id=owner_id,
        )
        session.add(row)
        session.flush()
        return ContentSourceSchema(
            id=row.id,
            name=row.name,
            source_type=row.source_type,
            locator=row.locator,
            collection_id=row.collection_id,
            allowed_domains=json.loads(row.allowed_domains_json or "[]"),
            enabled=bool(row.enabled),
            schedule_minutes=row.schedule_minutes,
            last_synced_at=row.last_synced_at,
            last_error=row.last_error,
            doc_count=row.doc_count,
            status=row.status,
            owner_id=row.owner_id,
            created_at=row.created_at,
        )


@router.post("/sources/{source_id}/sync")
async def sync_source(
    source_id: int,
    request: Request,
    container: ContainerDep,
    principal: CrawlAuthDep,
) -> dict[str, object]:
    """Queue a synchronization crawl job for a web/sitemap/RSS/Atom/URL source."""
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        src = session.get(ContentSource, source_id)
        if src is None or not _can_access(src.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Source not found.")
        if src.source_type not in {"web", "sitemap", "rss", "atom", "url"}:
            raise HTTPException(
                status_code=400,
                detail="Use /ingest/local-dir or /ingest/upload for local document sources.",
            )
        allowed = json.loads(src.allowed_domains_json or "[]")
        job: CrawlJob = CrawlJobRepository(session).create_job(
            seed_urls=[src.locator],
            max_depth=0 if src.source_type == "url" else 1,
            max_pages=25,
            allowed_domains=allowed,
            blocked_domains=[],
            collection_id=src.collection_id,
            status="queued",
        )
        job_id = job.id
        locator = src.locator
        src.status = "queued"
        src.last_synced_at = datetime.now(UTC)
        record_audit_event(
            session,
            action="source_sync",
            target=f"source:{source_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"crawl_job={job_id}",
        )
    await asyncio.to_thread(enqueue_crawl_job_task, container, job_id=job_id, seed_urls=[locator])
    return {"source_id": source_id, "crawl_job_id": job_id, "status": "queued"}


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(
    source_id: int,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> None:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        src = session.get(ContentSource, source_id)
        if src is None or not _can_access(src.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Source not found.")
        session.delete(src)


# --- Local Document Ingestion ---


@router.post("/ingest/upload", response_model=IngestResultSchema, status_code=201)
async def ingest_uploaded_document(
    container: ContainerDep,
    principal: IndexAuthDep,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[int | None, Form()] = None,
    source_id: Annotated[int | None, Form()] = None,
) -> IngestResultSchema:
    """Safely parse and index an uploaded PDF, DOCX, TXT, Markdown, or HTML file."""
    raw_name = Path(file.filename or "upload.txt").name
    data = await file.read(container.settings.max_upload_bytes + 1)
    if len(data) > container.settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Uploaded document exceeds size limit.")

    sha_prefix = compute_bytes_sha256(data)[:16]
    synthetic_url = f"https://local.invalid/uploads/{sha_prefix}/{quote(raw_name)}"
    try:
        ingested = await asyncio.to_thread(
            parse_local_document,
            filename=raw_name,
            data=data,
            source_url=synthetic_url,
            max_bytes=container.settings.max_upload_bytes,
        )
    except DocumentIngestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    mode = container.settings.deployment_mode
    doc_owner = principal.owner_id if mode == "multi_user" else None
    with container.ingest_lock, container.db.session() as session:
        if collection_id is not None:
            ensure_collection_access(session, collection_id, principal, mode)
        doc = container.document_indexer.index_parsed_page(
            session,
            ingested.parsed_page,
            http_status=200,
            doc_type="document",
            source_id=source_id,
            collection_id=collection_id,
            file_type=ingested.file_type,
            programming_lang=ingested.programming_lang,
            owner_id=doc_owner,
        )
        if source_id is not None:
            src = session.get(ContentSource, source_id)
            if src is not None and _can_access(src.owner_id, principal, mode):
                src.doc_count += 1
                src.last_synced_at = datetime.now(UTC)
        doc_id = doc.id
    container.bump_corpus_revision()
    return IngestResultSchema(indexed_count=1, document_ids=[doc_id])


@router.post("/ingest/local-dir", response_model=IngestResultSchema)
async def ingest_local_directory(
    payload: LocalDirIngestSchema,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> IngestResultSchema:
    """Index supported files inside an explicitly allowlisted PSE_LOCAL_INGEST_DIRS root."""
    roots = container.settings.local_ingest_dirs
    if not roots:
        raise HTTPException(
            status_code=400,
            detail="Local directory ingestion disabled until PSE_LOCAL_INGEST_DIRS is configured.",
        )

    def _collect_candidates() -> tuple[bool, bool, list[Path]]:
        resolved_dir = Path(payload.directory_path).expanduser().resolve()
        if not resolved_dir.is_dir():
            return False, False, []
        allowed = any(resolved_dir.is_relative_to(Path(r).expanduser().resolve()) for r in roots)
        if not allowed:
            return True, False, []
        it = resolved_dir.rglob("*") if payload.recursive else resolved_dir.glob("*")
        return True, True, sorted(it)

    exists_dir, allowed_dir, candidates = await asyncio.to_thread(_collect_candidates)
    if not exists_dir:
        raise HTTPException(status_code=400, detail="Target path is not an existing directory.")
    if not allowed_dir:
        raise HTTPException(
            status_code=400,
            detail="Directory escapes configured PSE_LOCAL_INGEST_DIRS boundaries.",
        )

    doc_ids: list[int] = []
    skipped: list[str] = []
    mode = container.settings.deployment_mode
    doc_owner = principal.owner_id if mode == "multi_user" else None

    for candidate in candidates:
        if len(doc_ids) >= payload.max_files:
            break
        if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        try:
            safe_file = safe_resolve_within_roots(candidate, roots)
            data = safe_file.read_bytes()
            rel_name = quote(safe_file.name)
            sha_prefix = compute_bytes_sha256(data)[:16]
            ingested = await asyncio.to_thread(
                parse_local_document,
                filename=safe_file.name,
                data=data,
                source_url=f"https://local.invalid/files/{sha_prefix}/{rel_name}",
                max_bytes=container.settings.max_upload_bytes,
            )
            with container.ingest_lock, container.db.session() as session:
                if payload.collection_id is not None:
                    ensure_collection_access(session, payload.collection_id, principal, mode)
                doc = container.document_indexer.index_parsed_page(
                    session,
                    ingested.parsed_page,
                    http_status=200,
                    doc_type="document",
                    source_id=payload.source_id,
                    collection_id=payload.collection_id,
                    file_type=ingested.file_type,
                    programming_lang=ingested.programming_lang,
                    owner_id=doc_owner,
                )
                doc_ids.append(doc.id)
        except (DocumentIngestionError, OSError) as exc:
            skipped.append(f"{candidate.name}: {exc}")

    if doc_ids:
        container.bump_corpus_revision()
    return IngestResultSchema(indexed_count=len(doc_ids), document_ids=doc_ids, skipped=skipped)


# --- Saved Searches ---


@router.get("/saved-searches", response_model=list[SavedSearchSchema])
def list_saved_searches(
    response: Response, container: ContainerDep, principal: ReadAuthDep
) -> list[SavedSearchSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(SavedSearch)
                .where(SavedSearch.owner_id == owner_id)
                .order_by(SavedSearch.id.desc())
            )
        )
    return [
        SavedSearchSchema(
            id=r.id,
            name=r.name,
            query_text=r.query_text,
            mode=r.mode,
            filters=json.loads(r.filters_json or "{}"),
            collection_id=r.collection_id,
            owner_id=r.owner_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/saved-searches", response_model=SavedSearchSchema, status_code=201)
def create_saved_search(
    payload: SavedSearchCreateSchema,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> SavedSearchSchema:
    mode = container.settings.deployment_mode
    owner_id = _tenant_owner(principal, mode)
    with container.db.session() as session:
        if payload.collection_id is not None:
            ensure_collection_access(session, payload.collection_id, principal, mode)
        row = SavedSearch(
            name=payload.name.strip(),
            query_text=payload.query_text.strip(),
            mode=payload.mode,
            filters_json=json.dumps(payload.filters, sort_keys=True),
            collection_id=payload.collection_id,
            owner_id=owner_id,
        )
        session.add(row)
        session.flush()
        return SavedSearchSchema(
            id=row.id,
            name=row.name,
            query_text=row.query_text,
            mode=row.mode,
            filters=json.loads(row.filters_json or "{}"),
            collection_id=row.collection_id,
            owner_id=row.owner_id,
            created_at=row.created_at,
        )


@router.delete("/saved-searches/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved_search(
    item_id: int,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> None:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        row = session.get(SavedSearch, item_id)
        if row is None or not _can_access(row.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Saved search not found.")
        session.delete(row)


# --- Bookmarks ---


@router.get("/bookmarks", response_model=list[BookmarkSchema])
def list_bookmarks(
    response: Response,
    container: ContainerDep,
    principal: ReadAuthDep,
    q: str | None = Query(default=None, max_length=128),
) -> list[BookmarkSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        stmt = select(Bookmark).where(Bookmark.owner_id == owner_id).order_by(Bookmark.id.desc())
        rows = list(session.scalars(stmt))
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            r
            for r in rows
            if needle in r.title.lower() or needle in r.url.lower() or needle in r.notes.lower()
        ]
    return [
        BookmarkSchema(
            id=r.id,
            document_id=r.document_id,
            url=r.url,
            title=r.title,
            notes=r.notes,
            collection_id=r.collection_id,
            owner_id=r.owner_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/bookmarks", response_model=BookmarkSchema, status_code=201)
def create_bookmark(
    payload: BookmarkCreateSchema,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> BookmarkSchema:
    clean_url = payload.url.strip()
    if not _is_valid_http_or_local_uri(clean_url):
        raise HTTPException(status_code=400, detail="Bookmark URL must use http:// or https://.")
    mode = container.settings.deployment_mode
    owner_id = _tenant_owner(principal, mode)
    with container.db.session() as session:
        if payload.collection_id is not None:
            ensure_collection_access(session, payload.collection_id, principal, mode)
        row = Bookmark(
            document_id=payload.document_id,
            url=clean_url,
            title=(payload.title or clean_url).strip()[:1024],
            notes=payload.notes.strip(),
            collection_id=payload.collection_id,
            owner_id=owner_id,
        )
        session.add(row)
        session.flush()
        return BookmarkSchema(
            id=row.id,
            document_id=row.document_id,
            url=row.url,
            title=row.title,
            notes=row.notes,
            collection_id=row.collection_id,
            owner_id=row.owner_id,
            created_at=row.created_at,
        )


@router.get("/bookmarks/export")
def export_bookmarks(
    container: ContainerDep,
    principal: ReadAuthDep,
) -> Response:
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(Bookmark).where(Bookmark.owner_id == owner_id).order_by(Bookmark.id.desc())
            )
        )
    data = [
        {
            "title": r.title,
            "url": r.url,
            "notes": r.notes,
            "collection_id": r.collection_id,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    return Response(
        content=json.dumps({"bookmarks": data}, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="bookmarks.json"',
            "Cache-Control": "no-store, private",
        },
    )


@router.delete("/bookmarks/{bookmark_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bookmark(
    bookmark_id: int,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> None:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        row = session.get(Bookmark, bookmark_id)
        if row is None or not _can_access(row.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Bookmark not found.")
        session.delete(row)


# --- Research Sessions ---


@router.get("/sessions", response_model=list[SessionSchema])
def list_sessions(
    response: Response, container: ContainerDep, principal: ReadAuthDep
) -> list[SessionSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(SearchSession)
                .where(SearchSession.owner_id == owner_id)
                .order_by(SearchSession.id.desc())
            )
        )
    return [
        SessionSchema(
            id=r.id,
            name=r.name,
            description=r.description,
            queries=json.loads(r.queries_json or "[]"),
            owner_id=r.owner_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/sessions", response_model=SessionSchema, status_code=201)
def create_session(
    payload: SessionCreateSchema,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> SessionSchema:
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        row = SearchSession(
            name=payload.name.strip(),
            description=payload.description.strip(),
            queries_json=json.dumps([q.strip() for q in payload.queries if q.strip()]),
            owner_id=owner_id,
        )
        session.add(row)
        session.flush()
        return SessionSchema(
            id=row.id,
            name=row.name,
            description=row.description,
            queries=json.loads(row.queries_json or "[]"),
            owner_id=row.owner_id,
            created_at=row.created_at,
        )


@router.put("/sessions/{session_id}", response_model=SessionSchema)
def update_session(
    session_id: int,
    payload: SessionUpdateSchema,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> SessionSchema:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        row = session.get(SearchSession, session_id)
        if row is None or not _can_access(row.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Session not found.")
        if payload.name is not None:
            row.name = payload.name.strip()
        if payload.description is not None:
            row.description = payload.description.strip()
        if payload.queries is not None:
            row.queries_json = json.dumps([q.strip() for q in payload.queries if q.strip()])
        session.flush()
        return SessionSchema(
            id=row.id,
            name=row.name,
            description=row.description,
            queries=json.loads(row.queries_json or "[]"),
            owner_id=row.owner_id,
            created_at=row.created_at,
        )


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(
    session_id: int,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> None:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        row = session.get(SearchSession, session_id)
        if row is None or not _can_access(row.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Session not found.")
        session.delete(row)
