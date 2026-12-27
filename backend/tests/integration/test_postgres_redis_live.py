"""Live PostgreSQL/pgvector and Redis integration tests (run in CI services job)."""

from __future__ import annotations

import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.crawler.queue_backend import PersistentSQLQueue, RedisListQueue
from app.database.models import CrawlQueueItem, Document, Domain, FederatedPeer
from app.database.postgres_schema import generate_postgres_search_ddl
from app.embeddings.pgvector_store import PgVectorStore
from app.main import create_app
from app.parser.html_parser import parse_html_document
from app.retrieval.postgres_fts_retriever import PostgresFtsRetriever
from app.security.rate_limiting import RedisRateLimitStore

PG_URL = os.getenv("PSE_TEST_POSTGRES_URL", "").strip()
REDIS_URL = os.getenv("PSE_TEST_REDIS_URL", "").strip()


@pytest.fixture()
def pg_session() -> Generator[Session, None, None]:
    if not PG_URL:
        pytest.skip("PSE_TEST_POSTGRES_URL not configured")
    engine = create_engine(PG_URL, future=True)
    # Exercise real portable Alembic migrations end-to-end against PostgreSQL
    prev = os.environ.get("PSE_DATABASE_URL")
    os.environ["PSE_DATABASE_URL"] = PG_URL
    try:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", PG_URL.replace("%", "%%"))
        command.upgrade(cfg, "head")
    finally:
        if prev is None:
            os.environ.pop("PSE_DATABASE_URL", None)
        else:
            os.environ["PSE_DATABASE_URL"] = prev

    ddl = generate_postgres_search_ddl(embedding_dimensions=8)
    with engine.begin() as conn:
        for stmt in ddl.split(";"):
            lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith("--")]
            clean = "\n".join(lines).strip()
            if clean:
                conn.execute(text(clean))
    session_factory = sessionmaker(bind=engine, future=True)
    with session_factory() as session:
        yield session
        session.rollback()
    engine.dispose()


def test_live_postgres_pgvector_fts_and_skip_locked_queue(pg_session: Session) -> None:
    dom = Domain(host="pgtest.example.org")
    pg_session.add(dom)
    pg_session.flush()

    doc = Document(
        domain_id=dom.id,
        url="https://pgtest.example.org/hnsw",
        normalized_url="https://pgtest.example.org/hnsw",
        title="PostgreSQL pgvector HNSW Guide",
        headings_text="Vector Cosine Retrieval",
        meta_description="Scalable search using tsvector GIN and pgvector HNSW.",
        main_text="PostgreSQL combines full-text tsvector ranking with pgvector cosine distance.",
        language="en",
        http_status=200,
        content_hash="0" * 64,
    )
    pg_session.add(doc)
    pg_session.flush()

    fts_hits = PostgresFtsRetriever().search(pg_session, query_text="pgvector ranking")
    assert fts_hits and fts_hits[0][0] == doc.id

    vec_store = PgVectorStore()
    vec_store.upsert_embedding(
        pg_session,
        document_id=doc.id,
        model_name="test-8d",
        model_version="1",
        vector=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    )
    sim_hits = vec_store.search_similar(
        pg_session,
        query_vector=[0.98, 0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        model_name="test-8d",
        model_version="1",
        top_k=5,
    )
    assert sim_hits and sim_hits[0][0] == doc.id
    assert sim_hits[0][1] > 0.95
    vec_store.delete_embedding(pg_session, doc.id)

    q = PersistentSQLQueue(pg_session)
    pg_session.query(CrawlQueueItem).delete()
    t1 = q.enqueue(
        url="https://pgtest.example.org/1", normalized_url="https://pgtest.example.org/1"
    )
    claimed = q.claim_next(worker_id="ci-pg-worker")
    assert claimed is not None and claimed.task_id == t1
    q.mark_done(t1)
    assert q.pending_count() == 0

    # Verify v0.7.0 migration 0006 schema (FederatedPeer + structured columns)
    peer = FederatedPeer(
        name="ci-peer",
        base_url="https://ci-peer.example.org",
        signing_alg="hmac-sha256",
        secret_env_var="PSE_CI_PEER_SECRET",
    )
    pg_session.add(peer)
    pg_session.flush()
    assert peer.id is not None
    assert doc.entities_json == "[]"
    assert doc.images_json == "[]"
    assert doc.code_symbols_json == "[]"


def test_live_full_app_stack_on_postgres_and_redis(pg_session: Session) -> None:
    if not PG_URL or not REDIS_URL:
        pytest.skip("PSE_TEST_POSTGRES_URL and PSE_TEST_REDIS_URL required")
    _ = pg_session  # ensures migrations & extensions are initialized
    settings = Settings(
        database_url=PG_URL,
        admin_api_key="ci-pg-admin",
        queue_backend="redis",
        redis_url=REDIS_URL,
        embedded_worker_enabled=False,
        rate_limit_search_per_minute=200,
    )
    app = create_app(settings)
    with app.state.container.db.session() as session:
        app.state.container.document_indexer.index_parsed_page(
            session,
            parse_html_document(
                "<html><title>Full Stack PG</title>"
                "<body><p>PostgreSQL end-to-end backend adapter check.</p></body></html>",
                base_url="https://fullstack.example.org/pg",
            ),
        )
    with TestClient(app) as client:
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["database_dialect"] == "postgresql"
        s = client.post("/api/v1/search", json={"q": "adapter check", "private_mode": True})
        assert s.status_code == 200
        assert s.json()["total_results"] >= 1
        assert "no-store" in s.headers.get("cache-control", "")


def test_live_redis_queue_and_atomic_lua_rate_limiter() -> None:
    if not REDIS_URL:
        pytest.skip("PSE_TEST_REDIS_URL not configured")
    q = RedisListQueue(redis_url=REDIS_URL, queue_key="pse:ci:queue")
    t1 = q.enqueue(url="https://redis.example.org/1", normalized_url="https://redis.example.org/1")
    claimed = q.claim_next(worker_id="ci-redis-worker")
    assert claimed is not None and claimed.task_id == t1
    assert claimed.attempts == 1
    assert q.processing_count() == 1
    assert q.requeue_processing(max_age_seconds=0) == 1
    claimed2 = q.claim_next(worker_id="ci-redis-worker")
    assert claimed2 is not None and claimed2.task_id == t1
    q.mark_done(t1)
    assert q.processing_count() == 0
    q.close()

    rl = RedisRateLimitStore(redis_url=REDIS_URL, window_seconds=60, key_prefix="pse:ci:rl")
    rl.reset()
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: rl.check("ci-race", "public", 5)[0], range(20)))
    assert sum(results) == 5
    rl.reset()
