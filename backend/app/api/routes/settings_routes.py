"""Runtime settings read (public) and administrative update endpoints."""

from __future__ import annotations

from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request, status

from app.api.dependencies import AdminAuthDep, ContainerDep, ReadAuthDep
from app.database.models import ApplicationSettings
from app.database.postgres_schema import detect_db_dialect
from app.database.repositories import SettingsRepository
from app.schemas.api import SettingsResponseSchema, SettingsUpdateSchema
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/settings", tags=["settings"])


def _to_schema(
    row: ApplicationSettings, embeddings_available: bool, *, backup_backend: str = "sqlite"
) -> SettingsResponseSchema:
    mode_val = row.default_search_mode
    mode: Literal["keyword", "semantic", "hybrid"] = (
        cast(Literal["keyword", "semantic", "hybrid"], mode_val)
        if mode_val in {"keyword", "semantic", "hybrid"}
        else "keyword"
    )
    safe_val = row.safe_search_mode
    safe: Literal["off", "moderate", "strict"] = (
        cast(Literal["off", "moderate", "strict"], safe_val)
        if safe_val in {"off", "moderate", "strict"}
        else "moderate"
    )
    rerank_val = row.reranker_mode
    reranker_mode: Literal["none", "proximity", "onnx_cross_encoder"] = (
        cast(Literal["none", "proximity", "onnx_cross_encoder"], rerank_val)
        if rerank_val in {"none", "proximity", "onnx_cross_encoder"}
        else "none"
    )
    return SettingsResponseSchema(
        default_search_mode=mode,
        default_page_size=row.default_page_size,
        max_page_size=row.max_page_size,
        bm25_k1=row.bm25_k1,
        bm25_b=row.bm25_b,
        rrf_k=row.rrf_k,
        keyword_weight=row.keyword_weight,
        semantic_weight=row.semantic_weight,
        freshness_weight=row.freshness_weight,
        pagerank_weight=row.pagerank_weight,
        anchor_weight=row.anchor_weight,
        reranker_mode=reranker_mode,
        reranker_top_k=row.reranker_top_k,
        safe_search_mode=safe,
        history_retention_days=row.history_retention_days,
        store_search_history=bool(row.store_search_history),
        offline_cache_enabled=bool(row.offline_cache_enabled),
        federation_enabled=bool(row.federation_enabled),
        clustering_enabled=bool(row.clustering_enabled),
        prf_enabled=bool(row.prf_enabled),
        allow_external_image_previews=bool(row.allow_external_image_previews),
        otel_enabled=bool(row.otel_enabled),
        backup_backend=backup_backend,
        embeddings_enabled=row.embeddings_enabled,
        embeddings_available=embeddings_available,
        embedding_model_name=row.embedding_model_name,
    )


@router.get("", response_model=SettingsResponseSchema)
def get_application_settings(container: ContainerDep, _: ReadAuthDep) -> SettingsResponseSchema:
    """Return non-sensitive search engine runtime configuration."""
    dialect = detect_db_dialect(container.settings.database_url)
    with container.db.session() as session:
        row = SettingsRepository(session).get_or_create(container.settings)
        emb_status = container.model_manager.status()
        return _to_schema(row, emb_status.available, backup_backend=dialect)


@router.put("", response_model=SettingsResponseSchema)
def update_application_settings(
    payload: SettingsUpdateSchema,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> SettingsResponseSchema:
    """Update search ranking and privacy settings (admin only)."""
    with container.db.session() as session:
        row = SettingsRepository(session).get_or_create(container.settings)
        updates = payload.model_dump(exclude_none=True)
        new_default_size = updates.get("default_page_size", row.default_page_size)
        new_max_size = updates.get("max_page_size", row.max_page_size)
        if new_default_size > new_max_size:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="default_page_size cannot exceed max_page_size.",
            )
        for field_name, value in updates.items():
            setattr(row, field_name, value)
        session.flush()
        record_audit_event(
            session,
            action="settings_update",
            target="application_settings",
            actor_token=extract_actor_token(request.headers),
            detail=f"updated_fields={','.join(sorted(updates.keys()))}",
        )
        next_enabled = row.embeddings_enabled
        next_model = row.embedding_model_name
        dialect = detect_db_dialect(container.settings.database_url)
        # Materialize schema before exiting session so commit succeeds prior to container reload
        response_schema = _to_schema(
            row, container.model_manager.status().available, backup_backend=dialect
        )

    container.refresh_embedding_settings(
        embeddings_enabled=next_enabled,
        embedding_model_name=next_model,
    )
    container.bump_corpus_revision()
    response_schema.embeddings_available = container.model_manager.status().available
    return response_schema
