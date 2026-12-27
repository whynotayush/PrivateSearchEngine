"""Health and corpus statistics endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select, text

from app.api.dependencies import ContainerDep, ReadAuthDep
from app.database.models import FederatedPeer
from app.database.postgres_schema import detect_db_dialect
from app.database.repositories import DocumentRepository, DomainRepository
from app.schemas.api import DomainSummarySchema, HealthResponse, StatsResponseSchema

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health_check(
    container: ContainerDep,
    strict: bool = Query(default=False, description="Return HTTP 503 when database is degraded"),
) -> HealthResponse:
    """Check database connectivity, indexed document count, and embedding availability."""
    db_ok = False
    doc_count = 0
    peer_count = 0
    try:
        with container.db.session() as session:
            session.execute(text("SELECT 1"))
            db_ok = True
            doc_count = DocumentRepository(session).count_documents()
            if container.settings.federation_enabled:
                peer_count = int(
                    session.scalar(
                        select(func.count(FederatedPeer.id)).where(FederatedPeer.enabled.is_(True))
                    )
                    or 0
                )
    except Exception:
        db_ok = False

    if strict and not db_ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connectivity check failed.",
        )

    emb_status = container.model_manager.status()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app_name=container.settings.app_name,
        version=container.settings.app_version,
        author=container.settings.author_name,
        repository=container.settings.repository_url,
        deployment_mode=container.settings.deployment_mode,
        queue_backend=container.settings.queue_backend,
        database_dialect=detect_db_dialect(container.settings.database_url),
        database_ok=db_ok,
        indexed_documents=doc_count,
        embeddings_enabled=emb_status.enabled,
        embeddings_available=emb_status.available,
        embedding_model=emb_status.model_name if emb_status.enabled else None,
        scheduler_enabled=container.settings.scheduler_enabled,
        federation_enabled=container.settings.federation_enabled,
        otel_enabled=container.settings.otel_enabled,
        peer_count=peer_count,
    )


@router.get("/stats", response_model=StatsResponseSchema)
def get_stats(container: ContainerDep, _: ReadAuthDep) -> StatsResponseSchema:
    """Return index, corpus, domain, and embedding readiness statistics."""
    with container.db.session() as session:
        corpus_stats = container.inverted_index.get_corpus_stats(session)
        fts5_count = container.ft_backend.count_rows(session)
        domains = DomainRepository(session).list_domains(limit=20)

    emb_status = container.model_manager.status()
    return StatsResponseSchema(
        total_documents=corpus_stats.total_documents,
        total_tokens=corpus_stats.total_tokens,
        avg_doc_length=round(corpus_stats.avg_doc_length, 2),
        vocabulary_size=corpus_stats.vocabulary_size,
        fts5_documents=fts5_count,
        embeddings_enabled=emb_status.enabled,
        embeddings_available=emb_status.available,
        embedding_model_name=emb_status.model_name if emb_status.enabled else None,
        top_domains=[
            DomainSummarySchema(
                host=d.host,
                doc_count=d.doc_count,
                crawl_delay_seconds=d.crawl_delay_seconds,
                last_crawled_at=d.last_crawled_at,
            )
            for d in domains
        ],
    )
