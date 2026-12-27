"""Unit and API regression tests for v1.0.0 security, privacy, IR, and starter-pack fixes."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.database.models import ApiKey
from app.database.session import DatabaseManager
from app.federation.signing import build_canonical_payload, sign_hmac_sha256
from app.main import create_app
from app.retrieval.instant_answers import compute_instant_answer
from app.security.auth import hash_api_key


def _make_client(tmp_path: Path, **overrides: object) -> tuple[TestClient, DatabaseManager]:
    db_file = tmp_path / "v10.db"
    cfg: dict[str, object] = {
        "database_url": f"sqlite:///{db_file}",
        "admin_api_key": "v10-admin-secret",
        "embedded_worker_enabled": False,
        "scheduler_enabled": False,
        "store_search_history": False,
    }
    cfg.update(overrides)
    settings = Settings(**cfg)  # type: ignore[arg-type]
    db = DatabaseManager(settings)
    db.create_schema()
    app = create_app(settings, db=db)
    return TestClient(app), db


def test_post_search_private_mode_never_federates(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path, federation_enabled=True)
    with (
        client,
        patch(
            "app.services.search_service.SearchService.merge_federated_results",
            new_callable=AsyncMock,
        ) as mock_fed,
    ):
        resp = client.post(
            "/api/v1/search",
            json={"q": "secret query", "private_mode": True, "federated": True},
        )
        assert resp.status_code == 200
        assert "no-store" in resp.headers.get("cache-control", "").lower()
        mock_fed.assert_not_awaited()
    db.dispose()


def test_federation_per_peer_rate_limit_enforced(tmp_path: Path) -> None:
    secret = "super-secret-peer-hmac-key"
    client, db = _make_client(
        tmp_path,
        federation_enabled=True,
        federation_signing_secret=secret,
        federation_rate_limit_per_peer_per_min=2,
    )

    def _signed_post(peer_name: str) -> int:
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex
        body = json.dumps({"q": "hello", "mode": "keyword", "page_size": 5}).encode("utf-8")
        canon = build_canonical_payload(
            method="POST", path="/api/v1/federation/query", timestamp=ts, nonce=nonce, body=body
        )
        sig = sign_hmac_sha256(secret, canon)
        resp = client.post(
            "/api/v1/federation/query",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-PSE-Federation-Peer": peer_name,
                "X-PSE-Federation-Alg": "hmac-sha256",
                "X-PSE-Federation-Timestamp": ts,
                "X-PSE-Federation-Nonce": nonce,
                "X-PSE-Federation-Signature": sig,
            },
        )
        return resp.status_code

    with client:
        assert _signed_post("alpha") == 200
        assert _signed_post("alpha") == 200
        assert _signed_post("alpha") == 429
        assert _signed_post("beta") == 200
    db.dispose()


def test_api_key_indexed_hash_lookup(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path, admin_api_key="", deployment_mode="protected")
    raw_valid = "pse_live_indexed_lookup_test_key_123"
    with db.session() as session:
        for i in range(6):
            session.add(
                ApiKey(
                    name=f"k-{i}",
                    key_prefix=f"pse_{i}",
                    key_hash=hash_api_key(f"dummy-{i}"),
                    scopes_json='["read"]',
                    owner_id=f"u-{i}",
                    is_active=True,
                    created_at=datetime.now(UTC),
                )
            )
        session.add(
            ApiKey(
                name="valid",
                key_prefix="pse_val",
                key_hash=hash_api_key(raw_valid),
                scopes_json='["read"]',
                owner_id="alice",
                is_active=True,
                created_at=datetime.now(UTC),
            )
        )
    with client:
        assert client.get("/api/v1/stats").status_code == 401
        assert client.get("/api/v1/stats", headers={"X-Admin-Token": "wrong"}).status_code == 403
        assert client.get("/api/v1/stats", headers={"X-Admin-Token": raw_valid}).status_code == 200
    db.dispose()


def test_starter_pack_and_code_vertical(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path)
    with client:
        res = client.post(
            "/api/v1/ingest/starter-pack",
            headers={"Authorization": "Bearer v10-admin-secret"},
        )
        assert res.status_code == 201
        data = res.json()
        assert data["indexed_count"] == 6
        assert len(data["document_ids"]) == 6

        s_doc = client.get("/api/v1/search?q=bm25f").json()
        assert s_doc["total_results"] >= 1

        s_code = client.get("/api/v1/search?q=compute_bm25_score&vertical=code").json()
        assert s_code["total_results"] >= 1
        assert any(r["programming_lang"] == "python" for r in s_code["results"])

        health = client.get("/api/v1/health").json()
        assert health["version"] == "1.1.0"
        assert "Ayush Anshuman Rout" in health["author"]
        assert "github.com/whynotayush/PrivateSearchEngine" in health["repository"]
        assert health["indexed_documents"] == 6
    db.dispose()


def test_proxy_url_encoding_and_expanded_instant_answers(tmp_path: Path) -> None:
    client, db = _make_client(tmp_path, allow_image_proxy=True)
    with client:
        # Check expanded instant answers
        pct = compute_instant_answer("15% of 240")
        assert pct is not None and pct.value == "36"

        col = compute_instant_answer("#1d4ed8")
        assert col is not None and col.value == "rgb(29, 78, 216)"

        cidr = compute_instant_answer("192.168.1.0/24")
        assert cidr is not None and "192.168.1.0" in cidr.value and "254 usable" in cidr.detail

        http_ans = compute_instant_answer("http 429")
        assert http_ans is not None and "429 Too Many Requests" in http_ans.value

        u_ans = compute_instant_answer("uuid")
        assert u_ans is not None and len(u_ans.value) == 36

        h_ans = compute_instant_answer("sha256 hello")
        assert h_ans is not None and h_ans.value.startswith("2cf24dba5fb0")

        ts_ans = compute_instant_answer("unix now")
        assert ts_ans is not None and ts_ans.value.isdigit()

        d_ans = compute_instant_answer("days until 2027-01-01")
        assert d_ans is not None and "day" in d_ans.value

        # Ensure image proxy query URLs preserve '&' parameters via percent-encoding
        html = (
            "<html><head><title>Photo Gallery</title></head>"
            '<body><main><img src="https://cdn.example.org/pic.png?w=800&fmt=png" alt="Sample"/>'
            "<p>Photo gallery test page with image.</p></main></body></html>"
        )
        up = client.post(
            "/api/v1/ingest/upload",
            headers={"Authorization": "Bearer v10-admin-secret"},
            files={"file": ("gallery.html", html.encode("utf-8"), "text/html")},
        )
        assert up.status_code == 201
        sr = client.get("/api/v1/search?q=gallery&vertical=images").json()
        assert sr["total_results"] >= 1
        proxy = sr["results"][0]["image_meta"]["proxy_url"]
        assert "%26" in proxy and "w%3D800" in proxy
    db.dispose()
