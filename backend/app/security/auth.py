"""Constant-time admin token and scoped multi-user API key RBAC auth (fail-closed)."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Header, HTTPException, Request, status
from sqlalchemy import select

from app.config import Settings, get_settings
from app.database.models import ApiKey

VALID_SCOPES = frozenset({"read", "crawl", "index", "admin"})


def hash_api_key(raw_key: str) -> str:
    """Compute SHA-256 hex digest of an API key (never persist raw credentials)."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def extract_bearer_token(authorization: str | None) -> str | None:
    """Parse Bearer token from Authorization header."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _resolve_runtime_settings(request: Request) -> Settings:
    container = getattr(request.app.state, "container", None)
    if container is not None and isinstance(container.settings, Settings):
        return container.settings
    return get_settings()


def _has_active_api_keys(request: Request) -> bool:
    container = getattr(request.app.state, "container", None)
    if container is None:
        return False
    with container.db.session() as session:
        existing = session.scalar(select(ApiKey.id).where(ApiKey.is_active.is_(True)).limit(1))
        return existing is not None


def _verify_credentials(
    request: Request,
    *,
    provided: str | None,
    required_scope: str,
) -> None:
    settings = _resolve_runtime_settings(request)
    expected = settings.admin_api_key.strip()
    has_db_keys = _has_active_api_keys(request)
    if not expected and not has_db_keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrative endpoints are disabled until PSE_ADMIN_API_KEY is configured.",
        )

    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing administrative authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if expected and hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        return

    container = getattr(request.app.state, "container", None)
    if container is not None and has_db_keys:
        digest = hash_api_key(provided)
        with container.db.session() as session:
            row = session.scalar(
                select(ApiKey).where(ApiKey.key_hash == digest, ApiKey.is_active.is_(True))
            )
            if row is not None and hmac.compare_digest(row.key_hash, digest):
                try:
                    raw_scopes = json.loads(row.scopes_json or "[]")
                    scopes = {str(s).lower() for s in raw_scopes if isinstance(s, str)}
                except (TypeError, json.JSONDecodeError):
                    scopes = set()
                if "admin" in scopes or required_scope in scopes:
                    row.last_used_at = datetime.now(UTC)
                    return
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"API key lacks required scope '{required_scope}'.",
                )

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Invalid administrative authentication token.",
    )


def require_scope(scope: str) -> Callable[..., None]:
    """Create a FastAPI dependency enforcing a specific RBAC scope."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"Unsupported scope: {scope}")

    def _checker(
        request: Request,
        x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
        authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    ) -> None:
        provided = x_admin_token.strip() if x_admin_token else extract_bearer_token(authorization)
        _verify_credentials(request, provided=provided, required_scope=scope)

    return _checker


def require_admin_token(
    request: Request,
    x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> None:
    """Verify bootstrap admin key or an active DB API key carrying 'admin' scope."""
    provided = x_admin_token.strip() if x_admin_token else extract_bearer_token(authorization)
    _verify_credentials(request, provided=provided, required_scope="admin")
