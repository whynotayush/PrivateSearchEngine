"""Constant-time admin token authentication (fail-closed by default)."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Header, HTTPException, Request, status

from app.config import Settings, get_settings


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


def require_admin_token(
    request: Request,
    x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> None:
    """Verify administrative token using constant-time comparison; fail closed if unconfigured."""
    settings = _resolve_runtime_settings(request)
    expected = settings.admin_api_key.strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrative endpoints are disabled until PSE_ADMIN_API_KEY is configured.",
        )

    provided = x_admin_token.strip() if x_admin_token else extract_bearer_token(authorization)
    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing administrative authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid administrative authentication token.",
        )
