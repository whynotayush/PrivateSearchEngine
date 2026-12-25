"""Live PostgreSQL/pgvector and Redis integration tests (run in CI services job)."""

from __future__ import annotations

import os
from collections.abc import Generator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.crawler.queue_backend import PersistentSQLQueue, RedisListQueue
from app.database.models import Base, CrawlQueueItem, Document, Domain
from app.database.postgres_schema import generate_postgres_search_ddl
from app.embeddings.pgvector_store import PgVectorStore
from app.retrieval.postgres_fts_retriever import PostgresFtsRetriever
from app.security.rate_limiting import RedisRateLimitStore

PG_URL = os.getenv("PSE_TEST_POSTGRES_URL", "").strip()
REDIS_URL = os.getenv("PSE_TEST_REDIS_URL", "").strip()


@pytest.fixture()
def pg_session() -> Generator[Session, None, None]:
    if not PG_URL:
        pytest.skip("PSE_TEST_POSTGRES_URL not configured")
    engine = create_engine(PG_URL, future=True)
    Base.metadata.create_all(engine)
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

    # PostgresFtsRetriever
    fts_hits = PostgresFtsRetriever().search(pg_session, query_text="pgvector ranking")
    assert fts_hits and fts_hits[0][0] == doc.id

    # PgVectorStore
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

    # PersistentSQLQueue FOR UPDATE SKIP LOCKED path
    q = PersistentSQLQueue(pg_session)
    pg_session.query(CrawlQueueItem).delete()
    t1 = q.enqueue(
        url="https://pgtest.example.org/1", normalized_url="https://pgtest.example.org/1"
    )
    claimed = q.claim_next(worker_id="ci-pg-worker")
    assert claimed is not None and claimed.task_id == t1
    q.mark_done(t1)
    assert q.pending_count() == 0


def test_live_redis_queue_and_rate_limiter() -> None:
    if not REDIS_URL:
        pytest.skip("PSE_TEST_REDIS_URL not configured")
    q = RedisListQueue(redis_url=REDIS_URL, queue_key="pse:ci:queue")
    t1 = q.enqueue(url="https://redis.example.org/1", normalized_url="https://redis.example.org/1")
    claimed = q.claim_next(worker_id="ci-redis-worker")
    assert claimed is not None and claimed.task_id == t1
    assert q.processing_count() == 1
    assert q.requeue_processing() == 1
    claimed2 = q.claim_next(worker_id="ci-redis-worker")
    assert claimed2 is not None and claimed2.task_id == t1
    q.mark_done(t1)
    assert q.processing_count() == 0

    rl = RedisRateLimitStore(redis_url=REDIS_URL, window_seconds=60, key_prefix="pse:ci:rl")
    rl.reset()
    assert rl.check("ci-client", "public", 2)[0] is True
    assert rl.check("ci-client", "public", 2)[0] is True
    assert rl.check("ci-client", "public", 2)[0] is False
    rl.reset()
