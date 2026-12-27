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
    Document,
    SavedSearch,
    SearchSession,
)
from app.ingestion.doc_parsers import (
    DocumentIngestionError,
    compute_bytes_sha256,
    parse_local_document,
)
from app.ingestion.local_sync import ingest_local_dir_sync
from app.security.auth import AuthPrincipal
from app.security.network_safety import UnsafeTargetError, validate_url_target
from app.services.audit import extract_actor_token, record_audit_event
from app.services.source_scheduler import dispatch_source_sync, finalize_source_schedule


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


def _validate_domain_filters(domains: list[str]) -> list[str]:
    clean: list[str] = []
    for raw in domains:
        d = raw.strip().lower().rstrip(".")
        if not d:
            continue
        if (
            "://" in d
            or "/" in d
            or any(ch.isspace() or ord(ch) < 32 for ch in d)
            or d in {"localhost", "local", "internal"}
            or d.endswith((".localhost", ".local", ".internal"))
            or len(d) > 253
        ):
            raise HTTPException(status_code=400, detail=f"Invalid domain filter: '{raw}'")
        clean.append(d)
    return clean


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
        doc_stmt = (
            select(Document.collection_id, func.count())
            .where(Document.collection_id.is_not(None), Document.is_duplicate_of_id.is_(None))
            .group_by(Document.collection_id)
        )
        src_stmt = (
            select(ContentSource.collection_id, func.count())
            .where(ContentSource.collection_id.is_not(None))
            .group_by(ContentSource.collection_id)
        )
        if mode == "multi_user" and "admin" not in principal.scopes:
            doc_stmt = doc_stmt.where(
                Document.owner_id.is_(None) | (Document.owner_id == principal.owner_id)
            )
            src_stmt = src_stmt.where(ContentSource.owner_id == principal.owner_id)
        doc_counts = dict(session.execute(doc_stmt).all())
        src_counts = dict(session.execute(src_stmt).all())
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
    request: Request,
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
        record_audit_event(
            session,
            action="collection_create",
            target=f"collection:{row.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"owner={owner_id}",
        )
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
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> None:
    with container.db.session() as session:
        row = ensure_collection_access(
            session, collection_id, principal, container.settings.deployment_mode
        )
        record_audit_event(
            session,
            action="collection_delete",
            target=f"collection:{collection_id}",
            actor_token=extract_actor_token(request.headers),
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
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> ContentSourceSchema:
    mode = container.settings.deployment_mode
    owner_id = _tenant_owner(principal, mode)
    locator = payload.locator.strip()
    allowed_domains = _validate_domain_filters(payload.allowed_domains)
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
        if not resolved.is_dir():
            raise HTTPException(status_code=400, detail="Target path is not an existing directory.")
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
            allowed_domains_json=json.dumps(allowed_domains),
            enabled=payload.enabled,
            schedule_minutes=payload.schedule_minutes,
            owner_id=owner_id,
        )
        session.add(row)
        session.flush()
        record_audit_event(
            session,
            action="source_create",
            target=f"source:{row.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"type={row.source_type}",
        )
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
    """Dispatch a sync for web, sitemap, RSS, Atom, URL, or local_dir sources."""
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        src = session.get(ContentSource, source_id)
        if src is None or not _can_access(src.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Source not found.")
        if src.source_type not in {"web", "sitemap", "rss", "atom", "url", "local_dir"}:
            raise HTTPException(
                status_code=400,
                detail="Use /ingest/upload for manual upload sources.",
            )
        session.expunge(src)

    try:
        sync_status, job_id, err = await dispatch_source_sync(container, src)
    except Exception as exc:
        await asyncio.to_thread(
            finalize_source_schedule,
            container,
            source_id=source_id,
            status="error",
            job_id=None,
            error=str(exc)[:500],
        )
        raise HTTPException(status_code=502, detail=f"Source sync failed: {exc}") from exc

    await asyncio.to_thread(
        finalize_source_schedule,
        container,
        source_id=source_id,
        status=sync_status,
        job_id=job_id,
        error=err,
    )
    with container.db.session() as session:
        record_audit_event(
            session,
            action="source_sync",
            target=f"source:{source_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"status={sync_status};job={job_id}",
        )
    if sync_status == "error":
        raise HTTPException(status_code=400, detail=err or "Source sync failed.")
    return {"source_id": source_id, "crawl_job_id": job_id, "status": sync_status}


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(
    source_id: int,
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> None:
    mode = container.settings.deployment_mode
    with container.db.session() as session:
        src = session.get(ContentSource, source_id)
        if src is None or not _can_access(src.owner_id, principal, mode):
            raise HTTPException(status_code=404, detail="Source not found.")
        record_audit_event(
            session,
            action="source_delete",
            target=f"source:{source_id}",
            actor_token=extract_actor_token(request.headers),
        )
        session.delete(src)


# --- Local Document Ingestion ---


@router.post("/ingest/upload", response_model=IngestResultSchema, status_code=201)
async def ingest_uploaded_document(
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
    file: Annotated[UploadFile, File()],
    collection_id: Annotated[int | None, Form()] = None,
    source_id: Annotated[int | None, Form()] = None,
) -> IngestResultSchema:
    """Safely parse and index an uploaded PDF, DOCX, TXT, Markdown, HTML, or code file."""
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
    emb_status = container.model_manager.status()
    with container.ingest_lock, container.db.session() as session:
        if collection_id is not None:
            ensure_collection_access(session, collection_id, principal, mode)
        src: ContentSource | None = None
        if source_id is not None:
            src = session.get(ContentSource, source_id)
            if src is None or not _can_access(src.owner_id, principal, mode):
                raise HTTPException(status_code=404, detail="Source not found.")
        doc = container.document_indexer.index_parsed_page(
            session,
            ingested.parsed_page,
            http_status=200,
            doc_type=ingested.doc_type,
            source_id=source_id,
            collection_id=collection_id,
            file_type=ingested.file_type,
            programming_lang=ingested.programming_lang,
            owner_id=doc_owner,
        )
        if (
            emb_status.enabled
            and emb_status.available
            and container.embedding_generator.ensure_document_embedding(session, doc)
        ):
            container.vector_store.invalidate_cache()
        if src is not None:
            src.doc_count = int(
                session.scalar(
                    select(func.count(Document.id)).where(
                        Document.source_id == src.id,
                        Document.is_duplicate_of_id.is_(None),
                    )
                )
                or 0
            )
            src.last_synced_at = datetime.now(UTC)
        doc_id = doc.id
        record_audit_event(
            session,
            action="ingest_upload",
            target=f"document:{doc_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"file_type={ingested.file_type};doc_type={ingested.doc_type}",
        )
    container.bump_corpus_revision()
    return IngestResultSchema(indexed_count=1, document_ids=[doc_id])


@router.post("/ingest/local-dir", response_model=IngestResultSchema)
async def ingest_local_directory(
    payload: LocalDirIngestSchema,
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> IngestResultSchema:
    """Index supported files inside an explicitly allowlisted PSE_LOCAL_INGEST_DIRS root."""
    mode = container.settings.deployment_mode
    doc_owner = principal.owner_id if mode == "multi_user" else None
    with container.db.session() as session:
        if payload.collection_id is not None:
            ensure_collection_access(session, payload.collection_id, principal, mode)
        if payload.source_id is not None:
            src = session.get(ContentSource, payload.source_id)
            if src is None or not _can_access(src.owner_id, principal, mode):
                raise HTTPException(status_code=404, detail="Source not found.")

    try:
        ingested, _skipped, _failed, errors = await asyncio.to_thread(
            ingest_local_dir_sync,
            container,
            directory_path=payload.directory_path,
            recursive=payload.recursive,
            max_files=payload.max_files,
            collection_id=payload.collection_id,
            source_id=payload.source_id,
            owner_id=doc_owner,
        )
    except DocumentIngestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Directory error: {exc}") from exc

    with container.db.session() as session:
        doc_stmt = select(Document.id).where(Document.doc_type.in_(["document", "code"]))
        if payload.source_id is not None:
            doc_stmt = doc_stmt.where(Document.source_id == payload.source_id)
        if payload.collection_id is not None:
            doc_stmt = doc_stmt.where(Document.collection_id == payload.collection_id)
        recent_ids = [
            int(i) for i in session.scalars(doc_stmt.order_by(Document.id.desc()).limit(ingested))
        ]
        record_audit_event(
            session,
            action="ingest_local_dir",
            target=f"source:{payload.source_id or 'ad_hoc'}",
            actor_token=extract_actor_token(request.headers),
            detail=f"indexed={ingested};errors={len(errors)}",
        )
    return IngestResultSchema(indexed_count=ingested, document_ids=recent_ids, skipped=errors)


_STARTER_DOCS: tuple[tuple[str, str, str, str], ...] = (
    (
        "welcome-guide.md",
        "Private Search Engine — Getting Started Guide",
        "docs",
        "# Private Search Engine — Getting Started Guide\n\n"
        "Welcome to your independent, privacy-first search engine. "
        "Zero external search APIs, zero ads, zero tracking.\n\n"
        "## What You Can Do Right Now\n\n"
        "- Search indexed pages, PDFs, DOCX files, Markdown notes, and code.\n"
        "- Use Instant Answers for math (`2+3*10`), percentages (`15% of 240`), "
        "colors (`#1d4ed8`), CIDR (`192.168.1.0/24`), dates, and `uuid`.\n"
        "- Click **Why ranked** to inspect BM25F weights, PageRank, and freshness.\n"
        "- Toggle **Private** mode for POST searches with zero URL params or history.\n"
        "- Open **Crawl & Index** or drop local files to grow your corpus.\n",
    ),
    (
        "query-operators.md",
        "Search Query Operators & Local Bangs Cheat Sheet",
        "docs",
        "# Search Query Operators & Local Bangs Cheat Sheet\n\n"
        "Combine boolean logic, field filters, and local-only bangs offline.\n\n"
        "## Operators\n\n"
        '- `"exact phrase"` — match adjacent words in exact order\n'
        "- `bm25 AND pagerank` / `bm25 OR rrf` / `-exclude` / `NOT spam`\n"
        "- `site:example.org` / `-site:ads.example` / `lang:en`\n"
        "- `intitle:ranking` / `inurl:docs` / `intext:fts5` / `filetype:pdf`\n"
        "- `prog:python` / `symbol:compute_bm25` / `before:2027-01-01`\n"
        "- `NEAR/3` proximity matching (e.g. `inverted NEAR/3 index`)\n\n"
        "## Local Bangs (Never Redirect Externally)\n\n"
        "- `!kw` keyword mode · `!hyb` hybrid RRF · `!sem` semantic mode\n"
        "- `!code` code vertical · `!img` image vertical · `!docs` docs vertical\n"
        "- `!date` sort newest first · `!strict` strict safe search\n",
    ),
    (
        "bm25f-ranking.md",
        "BM25F Ranking, PageRank & Hybrid Retrieval Explained",
        "docs",
        "# BM25F Ranking, PageRank & Hybrid Retrieval Explained\n\n"
        "Private Search Engine ranks documents using transparent IR math:\n\n"
        "1. **Field-Weighted BM25F**: Saturation (`k1 = 1.2`) and length norm "
        "(`b = 0.75`) across title (`3.0x`), headings (`2.0x`), and body (`1.0x`).\n"
        "2. **Damped PageRank & Anchor Text**: Hyperlink graph authority and "
        "incoming anchor-text relevance.\n"
        "3. **Proximity & Optional Reranking**: Minimum span window scoring "
        "plus optional local ONNX cross-encoder reranking.\n"
        "4. **Hybrid RRF**: Merges lexical BM25F and optional vector similarity "
        "via `1 / (k + rank)`.\n"
        "5. **Clustering & Diversity**: Collapses near-duplicate pages and caps "
        "per-domain clutter.\n",
    ),
    (
        "bm25_example.py",
        "BM25 Scoring Reference Implementation (Python)",
        "code",
        '"""Minimal reference implementation of Okapi BM25 scoring."""\n\n'
        "import math\n\n\n"
        "def compute_idf(total_docs: int, doc_freq: int) -> float:\n"
        '    """Standard Robertson-Sparck Jones inverse document frequency."""\n'
        "    return math.log(((total_docs - doc_freq + 0.5) / (doc_freq + 0.5)) + 1.0)\n\n\n"
        "def compute_bm25_score(\n"
        "    tf: int,\n"
        "    doc_len: int,\n"
        "    avgdl: float,\n"
        "    idf: float,\n"
        "    k1: float = 1.2,\n"
        "    b: float = 0.75,\n"
        ") -> float:\n"
        '    """Calculate single-term Okapi BM25 contribution."""\n'
        "    if tf <= 0 or avgdl <= 0:\n"
        "        return 0.0\n"
        "    denom = tf + k1 * (1.0 - b + b * (doc_len / avgdl))\n"
        "    return idf * ((tf * (k1 + 1.0)) / denom)\n",
    ),
    (
        "privacy-security.md",
        "Privacy Defaults & SSRF Security Architecture",
        "docs",
        "# Privacy Defaults & SSRF Security Architecture\n\n"
        "Security and privacy stay enabled by default across every client:\n\n"
        "- **History & Caching Off**: `store_search_history=false`, "
        "`offline_cache_enabled=false`, `allow_external_image_previews=false`, "
        "`federation_enabled=false`, and `otel_enabled=false`.\n"
        "- **SSRF & DNS Rebinding Defense**: Blocks loopback, RFC1918, "
        "link-local, NAT64, and metadata IPs across every redirect hop.\n"
        "- **Scoped RBAC & Constant-Time Auth**: Indexed SHA-256 hashed API keys "
        "with rotation, expiry, and `multi_user` tenant isolation.\n"
        "- **No Raw Query Telemetry**: Metrics and optional OTel spans never "
        "record user search strings or credentials.\n",
    ),
    (
        "multilingual-guide.md",
        "Multilingual Tokenization & Search Profiles",
        "docs",
        "# Multilingual Tokenization & Search Profiles\n\n"
        "Script-aware profiles avoid applying English stemming to other scripts:\n\n"
        "- **European**: English (Porter), Spanish, French, German, Portuguese, Italian\n"
        "- **Indic**: Hindi (`निजी खोज इंजन`), Bengali (`ব্যক্তিগত অনুসন্ধান`), "
        "Odia (`ବ୍ୟକ୍ତିଗତ ସନ୍ଧାନ`)\n"
        "- **CJK**: Japanese (`検索エンジン`), Korean (`검색 엔진`), "
        "Chinese (`搜索引擎`) with overlapping bigram segmentation\n",
    ),
)


@router.post("/ingest/starter-pack", response_model=IngestResultSchema, status_code=201)
async def ingest_starter_pack(
    request: Request,
    container: ContainerDep,
    principal: IndexAuthDep,
) -> IngestResultSchema:
    """Index 6 local built-in Markdown/Python reference docs for immediate first-run exploration."""
    mode = container.settings.deployment_mode
    doc_owner = principal.owner_id if mode == "multi_user" else None
    emb_status = container.model_manager.status()
    indexed_ids: list[int] = []
    with container.ingest_lock, container.db.session() as session:
        for fname, title, doc_type, content in _STARTER_DOCS:
            raw = content.encode("utf-8")
            synthetic_url = f"https://local.invalid/starter-pack/{fname}"
            ingested = await asyncio.to_thread(
                parse_local_document,
                filename=fname,
                data=raw,
                source_url=synthetic_url,
                max_bytes=container.settings.max_upload_bytes,
            )
            parsed_page = ingested.parsed_page
            if not parsed_page.title or parsed_page.title == fname:
                from dataclasses import replace

                parsed_page = replace(parsed_page, title=title)
            doc = container.document_indexer.index_parsed_page(
                session,
                parsed_page,
                http_status=200,
                doc_type=doc_type,
                file_type=ingested.file_type,
                programming_lang=ingested.programming_lang,
                owner_id=doc_owner,
            )
            if (
                emb_status.enabled
                and emb_status.available
                and container.embedding_generator.ensure_document_embedding(session, doc)
            ):
                container.vector_store.invalidate_cache()
            indexed_ids.append(doc.id)
        record_audit_event(
            session,
            action="ingest_starter_pack",
            target="starter_pack",
            actor_token=extract_actor_token(request.headers),
            detail=f"indexed={len(indexed_ids)}",
        )
    container.bump_corpus_revision()
    return IngestResultSchema(indexed_count=len(indexed_ids), document_ids=indexed_ids)


# --- Saved Searches ---


@router.get("/saved-searches", response_model=list[SavedSearchSchema])
def list_saved_searches(
    response: Response,
    container: ContainerDep,
    principal: ReadAuthDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=10000),
) -> list[SavedSearchSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(SavedSearch)
                .where(SavedSearch.owner_id == owner_id)
                .order_by(SavedSearch.id.desc())
                .limit(limit)
                .offset(offset)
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
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=10000),
) -> list[BookmarkSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        stmt = select(Bookmark).where(Bookmark.owner_id == owner_id).order_by(Bookmark.id.desc())
        if not (q and q.strip()):
            stmt = stmt.limit(limit).offset(offset)
        rows = list(session.scalars(stmt))
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            r
            for r in rows
            if needle in r.title.lower() or needle in r.url.lower() or needle in r.notes.lower()
        ][offset : offset + limit]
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
        if payload.document_id is not None:
            doc = session.get(Document, payload.document_id)
            if doc is None or (
                mode == "multi_user"
                and "admin" not in principal.scopes
                and doc.owner_id is not None
                and doc.owner_id != principal.owner_id
            ):
                raise HTTPException(status_code=404, detail="Referenced document not found.")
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
    response: Response,
    container: ContainerDep,
    principal: ReadAuthDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=10000),
) -> list[SessionSchema]:
    response.headers["Cache-Control"] = "no-store, private"
    owner_id = _tenant_owner(principal, container.settings.deployment_mode)
    with container.db.session() as session:
        rows = list(
            session.scalars(
                select(SearchSession)
                .where(SearchSession.owner_id == owner_id)
                .order_by(SearchSession.id.desc())
                .limit(limit)
                .offset(offset)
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
