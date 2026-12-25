"""Immutable administrative audit logging with SHA-256 token fingerprinting (never raw tokens)."""

from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import AdminAuditLog


def extract_actor_token(headers: dict[str, str] | object) -> str | None:
    """Extract credential string from request headers solely for one-way SHA-256 hashing."""
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    direct = getter("x-admin-token")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    auth = getter("authorization")
    if isinstance(auth, str) and auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def compute_actor_fingerprint(raw_token: str | None) -> str:
    """Return non-reversible SHA-256 prefix identifying an admin credential without leaking it."""
    if not raw_token:
        return "anonymous"
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()[:12]
    return f"sha256:{digest}"


def record_audit_event(
    session: Session,
    *,
    action: str,
    target: str,
    actor_token: str | None,
    status: str = "ok",
    detail: str = "",
) -> AdminAuditLog:
    """Persist an append-only administrative mutation record."""
    entry = AdminAuditLog(
        action=action[:64],
        target=target[:255],
        actor_fingerprint=compute_actor_fingerprint(actor_token),
        status=status[:32],
        detail=detail[:500],
    )
    session.add(entry)
    session.flush()
    return entry


def list_audit_events(session: Session, *, limit: int = 50) -> list[AdminAuditLog]:
    """Return most recent administrative audit log records newest-first."""
    stmt = (
        select(AdminAuditLog)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .limit(min(max(1, limit), 200))
    )
    return list(session.scalars(stmt))
