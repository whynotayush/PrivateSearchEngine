"""SSRF-validated, signed outbound federation client querying trusted self-hosted peers."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.federation.circuit_breaker import PeerCircuitBreaker
from app.federation.signing import build_canonical_payload, sign_ed25519, sign_hmac_sha256
from app.security.network_safety import DNSResolver, validate_url_syntax, validate_url_target

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PeerQueryTarget:
    """Resolved federation peer snapshot safe to use outside a SQLAlchemy session."""

    peer_id: int
    name: str
    base_url: str
    signing_alg: str
    secret_env_var: str | None
    timeout_ms: int


@dataclass(frozen=True, slots=True)
class FederatedHit:
    """Result item returned by a remote trusted peer."""

    peer_id: int
    peer_name: str
    peer_rank: int
    normalized_url: str
    url: str
    title: str
    domain: str
    snippet: str
    score: float


def _sign_headers(
    settings: Settings, target: PeerQueryTarget, *, path: str, body: bytes
) -> dict[str, str]:
    ts = str(int(time.time()))
    nonce = uuid.uuid4().hex
    canonical = build_canonical_payload(
        method="POST", path=path, timestamp=ts, nonce=nonce, body=body
    )
    alg = target.signing_alg.lower()
    if alg == "ed25519" and settings.federation_private_key_pem.strip():
        sig = sign_ed25519(settings.federation_private_key_pem, canonical)
    else:
        secret = (
            os.getenv(target.secret_env_var, "") if target.secret_env_var else ""
        ) or settings.federation_signing_secret
        alg = "hmac-sha256"
        sig = sign_hmac_sha256(secret, canonical) if secret else ""
    return {
        "Content-Type": "application/json",
        "X-PSE-Federation-Peer": settings.federation_instance_id or "local-node",
        "X-PSE-Federation-Alg": alg,
        "X-PSE-Federation-Timestamp": ts,
        "X-PSE-Federation-Nonce": nonce,
        "X-PSE-Federation-Signature": sig,
    }


async def _query_single_peer(
    settings: Settings,
    target: PeerQueryTarget,
    *,
    query: str,
    mode: str,
    vertical: str,
    page_size: int,
    breaker: PeerCircuitBreaker,
    resolver: DNSResolver | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, list[FederatedHit], float]:
    if not breaker.allow_request(target.peer_id):
        return False, [], 0.0
    start = time.perf_counter()
    endpoint = f"{target.base_url.rstrip('/')}/api/v1/federation/query"
    try:
        validate_url_syntax(endpoint)
        await asyncio.to_thread(
            validate_url_target,
            endpoint,
            allow_loopback=settings.federation_allow_loopback_in_tests,
            resolver=resolver,
        )
        body = json.dumps(
            {
                "q": query,
                "mode": mode,
                "vertical": vertical,
                "page_size": min(max(1, page_size), 20),
                "private_mode": True,
            }
        ).encode("utf-8")
        headers = _sign_headers(settings, target, path="/api/v1/federation/query", body=body)
        timeout = max(0.2, min(settings.federation_timeout_seconds, target.timeout_ms / 1000.0))
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            resp = await client.post(endpoint, content=body, headers=headers)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        if resp.status_code != 200:
            breaker.record_failure(target.peer_id)
            return False, [], latency_ms
        payload: dict[str, Any] = resp.json()
        raw_results = payload.get("results") or []
        hits: list[FederatedHit] = []
        for idx, item in enumerate(raw_results[:20]):
            if not isinstance(item, dict) or not item.get("url"):
                continue
            hits.append(
                FederatedHit(
                    peer_id=target.peer_id,
                    peer_name=target.name,
                    peer_rank=idx + 1,
                    normalized_url=str(item.get("normalized_url") or item["url"]),
                    url=str(item["url"]),
                    title=str(item.get("title") or item["url"])[:512],
                    domain=str(item.get("domain") or ""),
                    snippet=str(item.get("snippet") or "")[:360],
                    score=float(item.get("score") or 0.0),
                )
            )
        breaker.record_success(target.peer_id)
        return True, hits, latency_ms
    except Exception as exc:
        logger.warning(
            "Federation peer %s (%s) failed: %s", target.peer_id, target.name, type(exc).__name__
        )
        breaker.record_failure(target.peer_id)
        return False, [], round((time.perf_counter() - start) * 1000.0, 2)


async def fanout_federated_query(
    settings: Settings,
    targets: list[PeerQueryTarget],
    *,
    query: str,
    mode: str,
    vertical: str,
    page_size: int,
    breaker: PeerCircuitBreaker,
    resolver: DNSResolver | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[FederatedHit], int, int]:
    """Query enabled peers concurrently with strict timeouts; return (hits, queried, failed)."""
    if not settings.federation_enabled or not targets:
        return [], 0, 0
    capped = targets[: settings.federation_max_peers]
    outcomes = await asyncio.gather(
        *[
            _query_single_peer(
                settings,
                t,
                query=query,
                mode=mode,
                vertical=vertical,
                page_size=page_size,
                breaker=breaker,
                resolver=resolver,
                transport=transport,
            )
            for t in capped
        ],
        return_exceptions=True,
    )
    all_hits: list[FederatedHit] = []
    failed = 0
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            failed += 1
            continue
        ok, peer_hits, _lat = outcome
        if ok:
            all_hits.extend(peer_hits)
        else:
            failed += 1
    return all_hits, len(capped), failed
