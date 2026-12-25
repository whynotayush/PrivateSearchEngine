"""Database dialect detection and PostgreSQL + pgvector + tsvector DDL helpers."""

from __future__ import annotations

from typing import Literal

DatabaseDialect = Literal["sqlite", "postgresql", "other"]


def detect_db_dialect(database_url: str) -> DatabaseDialect:
    """Classify SQLAlchemy database URL into sqlite, postgresql, or other."""
    low = database_url.strip().lower()
    if low.startswith("sqlite"):
        return "sqlite"
    if low.startswith(("postgresql://", "postgresql+", "postgres://")):
        return "postgresql"
    return "other"


def generate_postgres_search_ddl(*, embedding_dimensions: int = 384) -> str:
    """Emit idempotent PostgreSQL DDL enabling tsvector GIN and pgvector HNSW indexes."""
    if embedding_dimensions < 8 or embedding_dimensions > 4096:
        raise ValueError("embedding_dimensions must be between 8 and 4096")
    return f"""-- Private Search Engine PostgreSQL Search & Vector Extension DDL
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS search_tsv tsvector
    GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(headings_text, '')), 'B') ||
        setweight(to_tsvector('english', coalesce(meta_description, '')), 'C') ||
        setweight(to_tsvector('english', coalesce(main_text, '')), 'D')
    ) STORED;

CREATE INDEX IF NOT EXISTS ix_documents_search_tsv_gin
    ON documents USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS document_embeddings_pg (
    document_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    model_name VARCHAR(255) NOT NULL,
    model_version VARCHAR(64) NOT NULL,
    embedding vector({embedding_dimensions}) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_document_embeddings_pg_hnsw
    ON document_embeddings_pg
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
"""


def build_pgvector_query_sql(
    *, top_k: int = 50, has_language: bool = False
) -> tuple[str, list[str]]:
    """Return parameterized SQL for cosine top-K similarity search on pgvector."""
    if top_k < 1 or top_k > 500:
        raise ValueError("top_k must be between 1 and 500")
    params = ["query_vec", "model_name", "model_version"]
    if has_language:
        params.extend(["language", "top_k"])
        sql = (
            "SELECT e.document_id, 1 - (e.embedding <=> CAST(:query_vec AS vector)) AS similarity "
            "FROM document_embeddings_pg e "
            "JOIN documents d ON d.id = e.document_id "
            "WHERE d.is_duplicate_of_id IS NULL "
            "AND e.model_name = :model_name "
            "AND e.model_version = :model_version "
            "AND d.language = :language "
            "ORDER BY e.embedding <=> CAST(:query_vec AS vector) ASC "
            "LIMIT :top_k"
        )
    else:
        params.append("top_k")
        sql = (
            "SELECT e.document_id, 1 - (e.embedding <=> CAST(:query_vec AS vector)) AS similarity "
            "FROM document_embeddings_pg e "
            "JOIN documents d ON d.id = e.document_id "
            "WHERE d.is_duplicate_of_id IS NULL "
            "AND e.model_name = :model_name "
            "AND e.model_version = :model_version "
            "ORDER BY e.embedding <=> CAST(:query_vec AS vector) ASC "
            "LIMIT :top_k"
        )
    return sql, params
