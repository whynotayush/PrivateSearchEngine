"""Multi-user scoped API key management endpoints (admin scope required)."""

from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.dependencies import AdminAuthDep, ContainerDep
from app.database.models import ApiKey
from app.security.auth import hash_api_key
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/admin/keys", tags=["admin-auth"])

ScopeName = Literal["read", "crawl", "index", "admin"]
_OWNER_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class ApiKeyCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    scopes: list[ScopeName] = Field(..., min_length=1, max_length=4)
    owner_id: str = Field(default="default", min_length=1, max_length=64)
    expires_at: datetime | None = None


class ApiKeyInfoSchema(BaseModel):
    id: int
    name: str
    key_prefix: str
    scopes: list[str]
    owner_id: str = "default"
    is_active: bool
    expires_at: datetime | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class ApiKeyCreatedSchema(ApiKeyInfoSchema):
    plaintext_key: str


def _mint_raw_key() -> tuple[str, str, str]:
    raw_key = f"pse_{secrets.token_urlsafe(32)}"
    return raw_key, raw_key[:12], hash_api_key(raw_key)


@router.post("", response_model=ApiKeyCreatedSchema, status_code=status.HTTP_201_CREATED)
def create_api_key(
    payload: ApiKeyCreateSchema,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> ApiKeyCreatedSchema:
    """Mint a scoped API key, persisting only its SHA-256 hash and returning plaintext once."""
    clean_name = payload.name.strip()
    clean_owner = payload.owner_id.strip() or "default"
    if not clean_name:
        raise HTTPException(status_code=400, detail="API key name must not be blank.")
    if not _OWNER_SLUG_RE.match(clean_owner):
        raise HTTPException(
            status_code=400,
            detail="owner_id must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$.",
        )
    if payload.expires_at is not None:
        exp_utc = (
            payload.expires_at.astimezone(UTC)
            if payload.expires_at.tzinfo is not None
            else payload.expires_at.replace(tzinfo=UTC)
        )
        if exp_utc <= datetime.now(UTC):
            raise HTTPException(status_code=400, detail="expires_at must be in the future.")
    else:
        exp_utc = None

    dedup_scopes = sorted(set(payload.scopes))
    raw_key, prefix, digest = _mint_raw_key()

    with container.db.session() as session:
        row = ApiKey(
            name=clean_name,
            key_prefix=prefix,
            key_hash=digest,
            scopes_json=json.dumps(dedup_scopes),
            owner_id=clean_owner,
            is_active=True,
            expires_at=exp_utc,
        )
        session.add(row)
        session.flush()
        record_audit_event(
            session,
            action="api_key_create",
            target=f"api_key:{row.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"prefix={prefix},owner={clean_owner},scopes={','.join(dedup_scopes)}",
        )
        return ApiKeyCreatedSchema(
            id=row.id,
            name=row.name,
            key_prefix=row.key_prefix,
            scopes=dedup_scopes,
            owner_id=row.owner_id,
            is_active=row.is_active,
            expires_at=row.expires_at,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked_at=row.revoked_at,
            plaintext_key=raw_key,
        )


@router.get("", response_model=list[ApiKeyInfoSchema])
def list_api_keys(
    container: ContainerDep,
    _: AdminAuthDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[ApiKeyInfoSchema]:
    """List API keys (prefix, scopes, owner, status, timestamps — never hash or plaintext)."""
    with container.db.session() as session:
        rows = list(
            session.scalars(select(ApiKey).order_by(ApiKey.id.desc()).offset(offset).limit(limit))
        )
    return [
        ApiKeyInfoSchema(
            id=r.id,
            name=r.name,
            key_prefix=r.key_prefix,
            scopes=json.loads(r.scopes_json or "[]"),
            owner_id=r.owner_id or "default",
            is_active=r.is_active,
            expires_at=r.expires_at,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            revoked_at=r.revoked_at,
        )
        for r in rows
    ]


@router.post("/{key_id}/rotate", response_model=ApiKeyCreatedSchema)
def rotate_api_key(
    key_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> ApiKeyCreatedSchema:
    """Atomically revoke an existing API key and mint a replacement with identical scopes/owner."""
    now = datetime.now(UTC)
    with container.db.session() as session:
        stmt = select(ApiKey).where(ApiKey.id == key_id)
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        old = session.scalar(stmt)
        if old is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"API key {key_id} not found.",
            )
        if not old.is_active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot rotate an already revoked API key.",
            )
        if old.expires_at is not None:
            exp_utc = (
                old.expires_at
                if old.expires_at.tzinfo is not None
                else old.expires_at.replace(tzinfo=UTC)
            )
            if exp_utc <= now:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot rotate an expired API key; mint a new key instead.",
                )
        old.is_active = False
        old.revoked_at = now
        scopes = json.loads(old.scopes_json or "[]")
        raw_key, prefix, digest = _mint_raw_key()
        replacement = ApiKey(
            name=old.name,
            key_prefix=prefix,
            key_hash=digest,
            scopes_json=old.scopes_json,
            owner_id=old.owner_id or "default",
            is_active=True,
            expires_at=old.expires_at,
        )
        session.add(replacement)
        session.flush()
        record_audit_event(
            session,
            action="api_key_rotate",
            target=f"api_key:{key_id}->{replacement.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"old_prefix={old.key_prefix},new_prefix={prefix}",
        )
        return ApiKeyCreatedSchema(
            id=replacement.id,
            name=replacement.name,
            key_prefix=replacement.key_prefix,
            scopes=scopes,
            owner_id=replacement.owner_id,
            is_active=replacement.is_active,
            expires_at=replacement.expires_at,
            created_at=replacement.created_at,
            last_used_at=replacement.last_used_at,
            revoked_at=replacement.revoked_at,
            plaintext_key=raw_key,
        )


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_api_key(
    key_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> None:
    """Revoke an existing active API key immediately (preserves original revocation timestamp)."""
    with container.db.session() as session:
        row = session.get(ApiKey, key_id)
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"API key {key_id} not found.",
            )
        if not row.is_active:
            return
        row.is_active = False
        row.revoked_at = datetime.now(UTC)
        record_audit_event(
            session,
            action="api_key_revoke",
            target=f"api_key:{key_id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"prefix={row.key_prefix}",
        )
