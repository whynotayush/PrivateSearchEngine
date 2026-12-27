"""PostgreSQL + pgvector runtime vector store adapter."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.postgres_schema import build_pgvector_query_sql

if TYPE_CHECKING:
    from app.retrieval.keyword_retriever import SearchFilters


def format_pgvector_literal(vector: Sequence[float]) -> str:
    """Serialize a float vector safely into pgvector text syntax '[x,y,z]'."""
    cleaned: list[str] = []
    for val in vector:
        fval = float(val)
        if not math.isfinite(fval):
            raise ValueError("Embedding vector contains non-finite values")
        cleaned.append(f"{fval:.8f}")
    if not cleaned:
        raise ValueError("Embedding vector cannot be empty")
    return "[" + ",".join(cleaned) + "]"


class PgVectorStore:
    """Stores and retrieves cosine-nearest embeddings from PostgreSQL document_embeddings_pg."""

    def upsert_embedding(
        self,
        session: Session,
        *,
        document_id: int,
        model_name: str,
        model_version: str,
        vector: Sequence[float],
    ) -> None:
        vec_literal = format_pgvector_literal(vector)
        session.execute(
            text(
                "INSERT INTO document_embeddings_pg "
                "(document_id, model_name, model_version, embedding) "
                "VALUES (:doc_id, :model_name, :model_version, CAST(:vec AS vector)) "
                "ON CONFLICT (document_id) DO UPDATE SET "
                "model_name = EXCLUDED.model_name, "
                "model_version = EXCLUDED.model_version, "
                "embedding = EXCLUDED.embedding, "
                "created_at = NOW()"
            ),
            {
                "doc_id": document_id,
                "model_name": model_name,
                "model_version": model_version,
                "vec": vec_literal,
            },
        )
        session.flush()

    def delete_embedding(self, session: Session, document_id: int) -> None:
        session.execute(
            text("DELETE FROM document_embeddings_pg WHERE document_id = :doc_id"),
            {"doc_id": document_id},
        )
        session.flush()

    def search_similar(
        self,
        session: Session,
        *,
        query_vector: Sequence[float],
        model_name: str,
        model_version: str,
        top_k: int = 50,
        filters: SearchFilters | None = None,
    ) -> list[tuple[int, float]]:
        """Execute cosine HNSW similarity search parameterized for pgvector."""
        has_lang = bool(filters and filters.language)
        sql, _ = build_pgvector_query_sql(top_k=min(max(top_k, 1), 500), has_language=has_lang)
        params: dict[str, object] = {
            "query_vec": format_pgvector_literal(query_vector),
            "model_name": model_name,
            "model_version": model_version,
            "top_k": min(max(top_k, 1), 500),
        }
        if has_lang and filters is not None:
            params["language"] = filters.language.lower() if filters.language else ""
        rows = session.execute(text(sql), params)
        return [(int(row[0]), float(row[1])) for row in rows]
