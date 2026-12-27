"""Constant-time admin token, scoped RBAC API key auth, and tenant principal resolution."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Header, HTTPException, Request, status
from sqlalchemy import or_, select

from app.config import Settings, get_settings
from app.database.models import ApiKey

VALID_SCOPES = frozenset({"read", "crawl", "index", "admin"})


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    """Authenticated caller identity passed to routes for RBAC & tenant isolation."""

    owner_id: str = "default"
    scopes: frozenset[str] = frozenset({"read"})
    key_id: int | None = None
    is_bootstrap: bool = False
    authenticated: bool = False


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


def _resolve_token(x_admin_token: str | None, authorization: str | None) -> str | None:
    cleaned = x_admin_token.strip() if x_admin_token else ""
    if cleaned:
        return cleaned
    return extract_bearer_token(authorization)


def _resolve_runtime_settings(request: Request) -> Settings:
    container = getattr(request.app.state, "container", None)
    if container is not None and isinstance(container.settings, Settings):
        return container.settings
    return get_settings()


def _audit_auth_failure(request: Request, *, required_scope: str, reason: str) -> None:
    container = getattr(request.app.state, "container", None)
    if container is None:
        return
    try:
        from app.services.audit import record_audit_event

        with container.db.session() as session:
            record_audit_event(
                session,
                action="auth_failure",
                target=request.url.path[:255],
                actor_token=None,
                status="denied",
                detail=f"scope={required_scope}; reason={reason}"[:250],
            )
    except Exception:
        # Never block auth rejection if audit write fails
        return


def _verify_credentials(
    request: Request,
    *,
    provided: str | None,
    required_scope: str,
) -> AuthPrincipal:
    settings = _resolve_runtime_settings(request)
    expected = settings.admin_api_key.strip()
    container = getattr(request.app.state, "container", None)

    if (
        provided
        and expected
        and hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
    ):
        return AuthPrincipal(
            owner_id="default",
            scopes=VALID_SCOPES,
            key_id=None,
            is_bootstrap=True,
            authenticated=True,
        )

    has_db_keys = False
    matched_row: ApiKey | None = None
    now = datetime.now(UTC)
    if container is not None:
        digest = hash_api_key(provided) if provided else None
        with container.db.session() as session:
            # O(1) indexed hash lookup confirmed with constant-time compare_digest (no 500-key cap).
            if digest is not None:
                candidate = session.scalar(
                    select(ApiKey).where(ApiKey.is_active.is_(True), ApiKey.key_hash == digest)
                )
                if candidate is not None:
                    exp = candidate.expires_at
                    exp_utc = (
                        exp if (exp is None or exp.tzinfo is not None) else exp.replace(tzinfo=UTC)
                    )
                    if (exp_utc is None or exp_utc > now) and hmac.compare_digest(
                        candidate.key_hash, digest
                    ):
                        matched_row = candidate
                        has_db_keys = True
            if matched_row is not None:
                # Throttle last_used_at updates to at most once every 60s.
                last = matched_row.last_used_at
                last_utc = (
                    last.replace(tzinfo=UTC) if (last is not None and last.tzinfo is None) else last
                )
                if last_utc is None or (now - last_utc).total_seconds() >= 60:
                    matched_row.last_used_at = now
                session.expunge(matched_row)
            elif not expected:
                active_any = session.scalar(
                    select(ApiKey.id)
                    .where(
                        ApiKey.is_active.is_(True),
                        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now),
                    )
                    .limit(1)
                )
                has_db_keys = active_any is not None

    if not expected and not has_db_keys:
        _audit_auth_failure(request, required_scope=required_scope, reason="unconfigured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrative endpoints are disabled until PSE_ADMIN_API_KEY is configured.",
        )

    if not provided:
        _audit_auth_failure(request, required_scope=required_scope, reason="missing_token")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if matched_row is not None:
        try:
            raw_scopes = json.loads(matched_row.scopes_json or "[]")
            scopes = frozenset(str(s).lower() for s in raw_scopes if isinstance(s, str))
        except (TypeError, json.JSONDecodeError):
            scopes = frozenset()
        if "admin" in scopes or required_scope in scopes:
            return AuthPrincipal(
                owner_id=matched_row.owner_id or "default",
                scopes=scopes,
                key_id=matched_row.id,
                is_bootstrap=False,
                authenticated=True,
            )
        _audit_auth_failure(request, required_scope=required_scope, reason="insufficient_scope")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"API key lacks required scope '{required_scope}'.",
        )

    _audit_auth_failure(request, required_scope=required_scope, reason="invalid_token")
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Invalid authentication token.",
    )


def require_scope(scope: str) -> Callable[..., AuthPrincipal]:
    """Create a FastAPI dependency enforcing a specific RBAC scope and returning principal."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"Unsupported scope: {scope}")

    def _checker(
        request: Request,
        x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
        authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    ) -> AuthPrincipal:
        provided = _resolve_token(x_admin_token, authorization)
        return _verify_credentials(request, provided=provided, required_scope=scope)

    return _checker


def require_read_access(
    request: Request,
    x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> AuthPrincipal:
    """Enforce read scope in protected/multi_user modes; allow anonymous default in local mode."""
    settings = _resolve_runtime_settings(request)
    provided = _resolve_token(x_admin_token, authorization)
    if settings.deployment_mode == "local" and not provided:
        return AuthPrincipal(owner_id="default", scopes=frozenset({"read"}), authenticated=False)
    if provided:
        return _verify_credentials(request, provided=provided, required_scope="read")
    return _verify_credentials(request, provided=None, required_scope="read")


def require_admin_token(
    request: Request,
    x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> AuthPrincipal:
    """Verify bootstrap admin key or an active DB API key carrying 'admin' scope."""
    provided = _resolve_token(x_admin_token, authorization)
    return _verify_credentials(request, provided=provided, required_scope="admin")
