"""Multi-user scoped API key management endpoints (admin scope required)."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.dependencies import AdminAuthDep, ContainerDep
from app.database.models import ApiKey
from app.security.auth import hash_api_key
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/admin/keys", tags=["admin-auth"])

ScopeName = Literal["read", "crawl", "index", "admin"]


class ApiKeyCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    scopes: list[ScopeName] = Field(..., min_length=1, max_length=4)


class ApiKeyInfoSchema(BaseModel):
    id: int
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class ApiKeyCreatedSchema(ApiKeyInfoSchema):
    plaintext_key: str


@router.post("", response_model=ApiKeyCreatedSchema, status_code=status.HTTP_201_CREATED)
def create_api_key(
    payload: ApiKeyCreateSchema,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> ApiKeyCreatedSchema:
    """Mint a scoped API key, persisting only its SHA-256 hash and returning plaintext once."""
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="API key name must not be blank.")
    dedup_scopes = sorted(set(payload.scopes))
    raw_key = f"pse_{secrets.token_urlsafe(32)}"
    prefix = raw_key[:12]
    digest = hash_api_key(raw_key)

    with container.db.session() as session:
        row = ApiKey(
            name=clean_name,
            key_prefix=prefix,
            key_hash=digest,
            scopes_json=json.dumps(dedup_scopes),
            is_active=True,
        )
        session.add(row)
        session.flush()
        record_audit_event(
            session,
            action="api_key_create",
            target=f"api_key:{row.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"prefix={prefix},scopes={','.join(dedup_scopes)}",
        )
        return ApiKeyCreatedSchema(
            id=row.id,
            name=row.name,
            key_prefix=row.key_prefix,
            scopes=dedup_scopes,
            is_active=row.is_active,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked_at=row.revoked_at,
            plaintext_key=raw_key,
        )


@router.get("", response_model=list[ApiKeyInfoSchema])
def list_api_keys(container: ContainerDep, _: AdminAuthDep) -> list[ApiKeyInfoSchema]:
    """List API keys (prefix, scopes, status, timestamps — never hash or plaintext)."""
    with container.db.session() as session:
        rows = list(session.scalars(select(ApiKey).order_by(ApiKey.id.desc())))
    return [
        ApiKeyInfoSchema(
            id=r.id,
            name=r.name,
            key_prefix=r.key_prefix,
            scopes=json.loads(r.scopes_json or "[]"),
            is_active=r.is_active,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            revoked_at=r.revoked_at,
        )
        for r in rows
    ]


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_api_key(
    key_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> None:
    """Revoke an existing API key immediately."""
    with container.db.session() as session:
        row = session.get(ApiKey, key_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"API key {key_id} not found.",
            )
        row.is_active = False
        row.revoked_at = datetime.now(UTC)
        record_audit_event(
            session,
            action="api_key_revoke",
            target=f"api_key:{key_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"prefix={row.key_prefix}",
        )
