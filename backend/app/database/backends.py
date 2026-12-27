"""Search-backend adapter unifying SQLite (FTS5 + NumPy) and PostgreSQL (tsvector + pgvector)."""

from __future__ import annotations

from typing import Protocol

from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.database.models import Document, VocabularyTerm
from app.database.postgres_schema import detect_db_dialect, generate_postgres_search_ddl
from app.embeddings.pgvector_store import PgVectorStore
from app.indexing.fts_index import SQLiteFTS5Index
from app.retrieval.postgres_fts_retriever import PostgresFtsRetriever


class FullTextBackend(Protocol):
    """Dialect-agnostic full-text mirror used by DocumentIndexer, IndexManager, and Suggest."""

    dialect_name: str

    def index_document(
        self,
        session: Session,
        *,
        doc_id: int,
        title: str,
        headings_text: str,
        meta_description: str,
        main_text: str,
        domain_host: str,
    ) -> None: ...

    def delete_document(self, session: Session, doc_id: int) -> None: ...

    def rebuild_all(self, session: Session) -> int: ...

    def count_rows(self, session: Session) -> int: ...

    def indexed_doc_ids(self, session: Session) -> set[int]: ...

    def suggest_surface_terms(
        self, session: Session, prefix: str, *, limit: int = 8
    ) -> list[str]: ...


class SQLiteFullTextBackend:
    """Adapter wrapping SQLiteFTS5Index."""

    dialect_name = "sqlite"

    def __init__(self, fts_index: SQLiteFTS5Index | None = None) -> None:
        self._fts = fts_index or SQLiteFTS5Index()

    @property
    def raw_fts(self) -> SQLiteFTS5Index:
        return self._fts

    def index_document(
        self,
        session: Session,
        *,
        doc_id: int,
        title: str,
        headings_text: str,
        meta_description: str,
        main_text: str,
        domain_host: str,
    ) -> None:
        from app.database.models import Document

        doc = session.get(Document, doc_id)
        if doc is not None:
            self._fts.index_document(session, doc)

    def delete_document(self, session: Session, doc_id: int) -> None:
        self._fts.delete_document(session, doc_id)

    def rebuild_all(self, session: Session) -> int:
        self._fts.rebuild(session)
        return self._fts.count_rows(session)

    def count_rows(self, session: Session) -> int:
        return self._fts.count_rows(session)

    def indexed_doc_ids(self, session: Session) -> set[int]:
        return {int(r[0]) for r in session.execute(text("SELECT doc_id FROM documents_fts"))}

    def suggest_surface_terms(self, session: Session, prefix: str, *, limit: int = 8) -> list[str]:
        return self._fts.suggest_surface_terms(session, prefix, limit=limit)


class PostgresFullTextBackend:
    """Adapter using PostgreSQL stored tsvector GIN column + pgvector HNSW."""

    dialect_name = "postgresql"

    def __init__(self) -> None:
        self.fts_retriever = PostgresFtsRetriever()
        self.pgvector_store = PgVectorStore()

    def ensure_extensions(self, session: Session, *, embedding_dimensions: int = 384) -> None:
        """Apply idempotent PostgreSQL tsvector/GIN and optional pgvector DDL."""
        ddl = generate_postgres_search_ddl(embedding_dimensions=embedding_dimensions)
        for stmt in ddl.split(";"):
            lines = [ln for ln in stmt.splitlines() if not ln.strip().startswith("--")]
            clean = "\n".join(lines).strip()
            if clean:
                session.execute(text(clean))

    def index_document(
        self,
        session: Session,  # noqa: ARG002
        *,
        doc_id: int,  # noqa: ARG002
        title: str,  # noqa: ARG002
        headings_text: str,  # noqa: ARG002
        meta_description: str,  # noqa: ARG002
        main_text: str,  # noqa: ARG002
        domain_host: str,  # noqa: ARG002
    ) -> None:
        # Generated stored tsvector column updates automatically on INSERT/UPDATE.
        return None

    def delete_document(self, session: Session, doc_id: int) -> None:
        try:
            with session.begin_nested():
                self.pgvector_store.delete_embedding(session, doc_id)
        except (OperationalError, ProgrammingError):
            # pgvector table may be absent when vector extension is not enabled;
            # savepoint rollback preserves the outer deletion transaction.
            return None

    def rebuild_all(self, session: Session) -> int:
        return self.count_rows(session)

    def count_rows(self, session: Session) -> int:
        return int(
            session.scalar(
                select(func.count(Document.id)).where(Document.is_duplicate_of_id.is_(None))
            )
            or 0
        )

    def indexed_doc_ids(self, session: Session) -> set[int]:
        try:
            with session.begin_nested():
                rows = session.execute(
                    text(
                        "SELECT id FROM documents "
                        "WHERE is_duplicate_of_id IS NULL AND search_tsv IS NOT NULL"
                    )
                )
                return {int(r[0]) for r in rows}
        except (OperationalError, ProgrammingError):
            return set()

    def suggest_surface_terms(self, session: Session, prefix: str, *, limit: int = 8) -> list[str]:
        cleaned = prefix.strip().lower()
        if not cleaned:
            return []
        escaped = cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = (
            select(VocabularyTerm.term)
            .where(VocabularyTerm.term.like(f"{escaped}%", escape="\\"))
            .order_by(VocabularyTerm.document_frequency.desc(), VocabularyTerm.term.asc())
            .limit(limit)
        )
        return [str(t) for t in session.scalars(stmt)]


def create_full_text_backend(database_url: str) -> FullTextBackend:
    """Instantiate the dialect-appropriate full-text backend adapter."""
    if detect_db_dialect(database_url) == "postgresql":
        return PostgresFullTextBackend()
    return SQLiteFullTextBackend()
