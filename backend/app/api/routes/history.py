"""Local search history inspection and deletion endpoints (scoped by caller identity)."""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.dependencies import ContainerDep, ReadAuthDep
from app.database.repositories import HistoryRepository, SettingsRepository
from app.schemas.api import (
    ClearHistoryResponseSchema,
    HistoryEntrySchema,
    HistoryListResponseSchema,
)

router = APIRouter(prefix="/history", tags=["history"])


@router.get("", response_model=HistoryListResponseSchema)
def get_search_history(
    response: Response,
    container: ContainerDep,
    principal: ReadAuthDep,
    limit: int = Query(default=20, ge=1, le=100),
) -> HistoryListResponseSchema:
    """Return recent locally persisted search history scoped to the caller."""
    response.headers["Cache-Control"] = "no-store, private"
    with container.db.session() as session:
        settings_row = SettingsRepository(session).get_or_create(container.settings)
        history_repo = HistoryRepository(session)
        history_repo.purge_older_than(
            settings_row.history_retention_days, owner_id=principal.owner_id
        )
        rows = history_repo.list_recent(limit=limit, owner_id=principal.owner_id)

    return HistoryListResponseSchema(
        items=[
            HistoryEntrySchema(
                id=row.id,
                query_text=row.query_text,
                mode=row.mode,
                result_count=row.result_count,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )


@router.delete("", response_model=ClearHistoryResponseSchema)
def clear_search_history(
    container: ContainerDep,
    principal: ReadAuthDep,
) -> ClearHistoryResponseSchema:
    """Delete stored search history records belonging to the caller."""
    with container.db.session() as session:
        deleted = HistoryRepository(session).clear_all(owner_id=principal.owner_id)
    return ClearHistoryResponseSchema(deleted_count=deleted)
