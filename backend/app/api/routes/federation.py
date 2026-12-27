"""Opt-in cryptographically signed federation routes and privacy-gated image proxy."""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.dependencies import AdminAuthDep, ContainerDep, SearchServiceDep
from app.crawler.fetcher import SafeHttpFetcher
from app.crawler.policies import CrawlPolicy
from app.database.models import FederatedPeer
from app.federation.signing import (
    build_canonical_payload,
    is_timestamp_fresh,
    public_key_fingerprint,
    verify_ed25519,
    verify_hmac_sha256,
)
from app.security.network_safety import validate_url_syntax, validate_url_target
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(tags=["federation"])

_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")


class FederationPeerCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    base_url: str = Field(..., min_length=8, max_length=1024)
    enabled: bool = True
    signing_alg: Literal["hmac-sha256", "ed25519"] = "hmac-sha256"
    secret_env_var: str | None = Field(default=None, max_length=128)
    public_key_pem: str | None = Field(default=None, max_length=4096)
    timeout_ms: int = Field(default=2500, ge=200, le=15000)


class FederationPeerResponseSchema(BaseModel):
    id: int
    name: str
    base_url: str
    enabled: bool
    signing_alg: str
    secret_env_var: str | None = None
    public_key_fingerprint: str | None = None
    timeout_ms: int
    trust_tier: str
    last_ping_at: datetime | None = None
    last_ping_ok: bool | None = None
    last_latency_ms: float | None = None
    last_error: str | None = None


class FederationPingResponseSchema(BaseModel):
    peer_id: int
    ok: bool
    status_code: int | None = None
    latency_ms: float | None = None
    remote_version: str | None = None
    signature_valid: bool | None = None
    error: str | None = None


class FederationInboundQuerySchema(BaseModel):
    q: str = Field(..., min_length=1, max_length=512)
    mode: Literal["keyword", "semantic", "hybrid"] = "keyword"
    vertical: Literal["all", "web", "news", "documents", "docs", "code", "images"] = "all"
    page_size: int = Field(default=10, ge=1, le=20)
    private_mode: bool = True


def _peer_to_schema(row: FederatedPeer) -> FederationPeerResponseSchema:
    return FederationPeerResponseSchema(
        id=row.id,
        name=row.name,
        base_url=row.base_url,
        enabled=bool(row.enabled),
        signing_alg=row.signing_alg,
        secret_env_var=row.secret_env_var,
        public_key_fingerprint=row.public_key_fingerprint,
        timeout_ms=row.timeout_ms,
        trust_tier=row.trust_tier,
        last_ping_at=row.last_ping_at,
        last_ping_ok=row.last_ping_ok,
        last_latency_ms=row.last_latency_ms,
        last_error=row.last_error,
    )


@router.get("/federation/peers", response_model=list[FederationPeerResponseSchema])
def list_federation_peers(
    container: ContainerDep, _: AdminAuthDep
) -> list[FederationPeerResponseSchema]:
    with container.db.session() as session:
        rows = list(session.scalars(select(FederatedPeer).order_by(FederatedPeer.id.asc())))
    return [_peer_to_schema(r) for r in rows]


@router.post(
    "/federation/peers",
    response_model=FederationPeerResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def create_federation_peer(
    payload: FederationPeerCreateSchema,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> FederationPeerResponseSchema:
    clean_url = payload.base_url.strip().rstrip("/")
    try:
        validate_url_syntax(clean_url)
        await asyncio.to_thread(
            validate_url_target,
            clean_url,
            allow_loopback=container.settings.federation_allow_loopback_in_tests,
            resolver=container.crawler_resolver,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Peer URL failed SSRF validation: {exc}"
        ) from exc

    env_var = payload.secret_env_var.strip() if payload.secret_env_var else None
    if env_var and not _ENV_NAME_RE.match(env_var):
        raise HTTPException(
            status_code=400,
            detail="secret_env_var must be an uppercase env var name (e.g. PSE_PEER_ALPHA_SECRET).",
        )
    pub_pem = payload.public_key_pem.strip() if payload.public_key_pem else None
    fp = (
        public_key_fingerprint(pub_pem)
        if pub_pem
        else (public_key_fingerprint(env_var) if env_var else None)
    )

    with container.db.session() as session:
        existing = session.scalar(select(FederatedPeer).where(FederatedPeer.base_url == clean_url))
        if existing is not None:
            raise HTTPException(status_code=409, detail="Peer with this base_url already exists.")
        row = FederatedPeer(
            name=payload.name.strip()[:128],
            base_url=clean_url,
            enabled=payload.enabled,
            signing_alg=payload.signing_alg,
            secret_env_var=env_var,
            public_key_pem=pub_pem,
            public_key_fingerprint=fp,
            timeout_ms=payload.timeout_ms,
        )
        session.add(row)
        session.flush()
        record_audit_event(
            session,
            action="federation_peer_create",
            target=f"peer:{row.id}",
            actor_token=extract_actor_token(request.headers),
            detail=f"alg={row.signing_alg}",
        )
        return _peer_to_schema(row)


@router.delete("/federation/peers/{peer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_federation_peer(
    peer_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> None:
    with container.db.session() as session:
        row = session.get(FederatedPeer, peer_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Peer {peer_id} not found.")
        session.delete(row)
        record_audit_event(
            session,
            action="federation_peer_delete",
            target=f"peer:{peer_id}",
            actor_token=extract_actor_token(request.headers),
        )


@router.post("/federation/peers/{peer_id}/ping", response_model=FederationPingResponseSchema)
async def ping_federation_peer(
    peer_id: int,
    container: ContainerDep,
    _: AdminAuthDep,
) -> FederationPingResponseSchema:
    with container.db.session() as session:
        row = session.get(FederatedPeer, peer_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Peer {peer_id} not found.")
        base_url = row.base_url
        timeout_ms = row.timeout_ms

    endpoint = f"{base_url.rstrip('/')}/api/v1/health"
    start = time.perf_counter()
    ok = False
    code: int | None = None
    remote_ver: str | None = None
    err: str | None = None
    try:
        validate_url_syntax(endpoint)
        await asyncio.to_thread(
            validate_url_target,
            endpoint,
            allow_loopback=container.settings.federation_allow_loopback_in_tests,
            resolver=container.crawler_resolver,
        )
        async with httpx.AsyncClient(
            timeout=max(0.2, timeout_ms / 1000.0),
            follow_redirects=False,
            trust_env=False,
            transport=container.crawler_transport,
        ) as client:
            resp = await client.get(endpoint)
        code = resp.status_code
        ok = code == 200
        if ok:
            body: dict[str, Any] = resp.json()
            remote_ver = str(body.get("version") or "")
        else:
            err = f"HTTP {code}"
    except Exception as exc:
        err = f"{type(exc).__name__}"
    latency_ms = round((time.perf_counter() - start) * 1000.0, 2)

    with container.db.session() as session:
        peer = session.get(FederatedPeer, peer_id)
        if peer is not None:
            peer.last_ping_at = datetime.now(UTC)
            peer.last_ping_ok = ok
            peer.last_latency_ms = latency_ms
            peer.last_error = err

    return FederationPingResponseSchema(
        peer_id=peer_id,
        ok=ok,
        status_code=code,
        latency_ms=latency_ms,
        remote_version=remote_ver,
        error=err,
    )


@router.post("/federation/query")
async def inbound_federated_query(
    request: Request,
    response: Response,
    container: ContainerDep,
    service: SearchServiceDep,
) -> dict[str, Any]:
    """Inbound signed peer-to-peer query endpoint (always private_mode, never logs/stores q)."""
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    if not container.settings.federation_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Federation endpoint is disabled.",
        )
    ts = request.headers.get("x-pse-federation-timestamp", "").strip()
    nonce = request.headers.get("x-pse-federation-nonce", "").strip()
    sig = request.headers.get("x-pse-federation-signature", "").strip()
    alg = request.headers.get("x-pse-federation-alg", "hmac-sha256").strip().lower()
    peer_header = request.headers.get("x-pse-federation-peer", "").strip()[:64]
    if not ts or not nonce or not sig or not is_timestamp_fresh(ts):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or expired federation signature headers.",
        )

    # Enforce configured per-peer rate limit before costly crypto verification.
    rate_limiter = getattr(request.app.state, "rate_limiter", None)
    if rate_limiter is not None:
        peer_bucket_key = f"fed:{peer_header or 'anon'}"
        allowed, retry_after = rate_limiter.check(
            peer_bucket_key,
            "federation",
            container.settings.federation_rate_limit_per_peer_per_min,
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Federation peer rate limit exceeded.",
                headers={"Retry-After": str(max(1, retry_after))},
            )

    body = await request.body()
    canonical = build_canonical_payload(
        method="POST", path=request.url.path, timestamp=ts, nonce=nonce, body=body
    )

    verified = False
    if alg == "hmac-sha256":
        secret = container.settings.federation_signing_secret.strip()
        verified = verify_hmac_sha256(secret, canonical, sig)
    elif alg == "ed25519":
        with container.db.session() as session:
            stmt = select(FederatedPeer).where(
                FederatedPeer.enabled.is_(True),
                FederatedPeer.public_key_pem.is_not(None),
            )
            if peer_header:
                matched_pems = [
                    str(p.public_key_pem)
                    for p in session.scalars(stmt.where(FederatedPeer.name == peer_header).limit(5))
                ]
                pems = (
                    matched_pems
                    if matched_pems
                    else [str(p.public_key_pem) for p in session.scalars(stmt.limit(25))]
                )
            else:
                pems = [str(p.public_key_pem) for p in session.scalars(stmt.limit(25))]
        verified = any(verify_ed25519(pem, canonical, sig) for pem in pems)
    if not verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid federation signature.",
        )
    if not container.federation_nonce_cache.record_if_new(nonce):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Replayed federation nonce rejected.",
        )

    try:
        payload = FederationInboundQuerySchema.model_validate(json.loads(body.decode("utf-8")))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid federated query payload.") from exc

    res = service.search(
        q=payload.q,
        mode=payload.mode,
        vertical=payload.vertical,
        page=1,
        page_size=payload.page_size,
        explain=False,
        private_mode=True,
        owner_id="default",
        enforce_tenant=True,
    )
    return {
        "instance_id": container.settings.federation_instance_id or "peer",
        "results": [
            {
                "url": item.url,
                "normalized_url": item.normalized_url,
                "title": item.title,
                "domain": item.domain,
                "snippet": "".join(seg.text for seg in item.snippet_segments)[:360],
                "score": item.score,
            }
            for item in res.results
        ],
    }


@router.get("/images/proxy")
async def proxy_image_preview(
    container: ContainerDep,
    url: str = Query(..., min_length=8, max_length=2048),
) -> Response:
    """Opt-in SSRF-safe raster image proxy (disabled by default, strips cookies/Referer)."""
    if not container.settings.allow_image_proxy:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Image proxy is disabled (set PSE_ALLOW_IMAGE_PROXY=true to opt in).",
        )
    try:
        validate_url_syntax(url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid image URL.") from exc

    policy = CrawlPolicy(
        max_depth=0,
        max_pages=1,
        respect_robots=False,
        allow_loopback_in_tests=container.settings.crawler_allow_loopback_in_tests,
        timeout_seconds=min(8.0, container.settings.crawler_timeout_seconds),
        max_response_bytes=container.settings.image_proxy_max_bytes,
        max_redirects=2,
    )
    async with SafeHttpFetcher(
        user_agent=container.settings.crawler_user_agent,
        policy=policy,
        resolver=container.crawler_resolver,
        transport=container.crawler_transport,
    ) as fetcher:
        fetched = await fetcher.fetch_image_bytes(
            url, max_bytes=container.settings.image_proxy_max_bytes
        )
    if fetched is None:
        raise HTTPException(status_code=404, detail="Image unavailable or unsupported MIME type.")
    body, mime = fetched
    return Response(
        content=body,
        media_type=mime,
        headers={
            "Cache-Control": "no-store, private",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )
