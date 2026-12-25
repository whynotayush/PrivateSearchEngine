"""SQLite FTS5 virtual table backend synchronized transactionally with documents."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database.models import Document, Domain
from app.database.repositories import escape_like
from app.security.validation import escape_fts5_term


class SQLiteFTS5Index:
    """SQLite FTS5 full-text index backend for fast candidate filtering and cross-checking."""

    def index_document(self, session: Session, document: Document) -> None:
        """Upsert a canonical document into documents_fts."""
        self.delete_document(session, document.id)
        if document.is_duplicate_of_id is not None:
            return
        domain_host = document.domain.host if document.domain is not None else ""
        session.execute(
            text(
                """
                INSERT INTO documents_fts (
                    doc_id, title, headings_text, meta_description, main_text, domain_host
                ) VALUES (
                    :doc_id, :title, :headings_text, :meta_description, :main_text, :domain_host
                )
                """
            ),
            {
                "doc_id": document.id,
                "title": document.title,
                "headings_text": document.headings_text,
                "meta_description": document.meta_description,
                "main_text": document.main_text,
                "domain_host": domain_host,
            },
        )

    def delete_document(self, session: Session, document_id: int) -> None:
        """Remove a document entry from documents_fts."""
        session.execute(
            text("DELETE FROM documents_fts WHERE doc_id = :doc_id"),
            {"doc_id": document_id},
        )

    def rebuild(self, session: Session) -> None:
        """Clear and rebuild documents_fts from all non-duplicate documents."""
        session.execute(text("DELETE FROM documents_fts"))
        rows = session.execute(
            select(Document, Domain.host)
            .join(Domain, Document.domain_id == Domain.id)
            .where(Document.is_duplicate_of_id.is_(None))
            .order_by(Document.id.asc())
        )
        for doc, host in rows:
            session.execute(
                text(
                    """
                    INSERT INTO documents_fts (
                        doc_id, title, headings_text, meta_description, main_text, domain_host
                    ) VALUES (
                        :doc_id, :title, :headings_text, :meta_description, :main_text, :domain_host
                    )
                    """
                ),
                {
                    "doc_id": doc.id,
                    "title": doc.title,
                    "headings_text": doc.headings_text,
                    "meta_description": doc.meta_description,
                    "main_text": doc.main_text,
                    "domain_host": host,
                },
            )

    def search_candidates(
        self, session: Session, raw_terms: list[str], *, limit: int = 200
    ) -> list[tuple[int, float]]:
        """Execute a safe parameterized FTS5 MATCH query returning (doc_id, bm25_rank)."""
        escaped = [escape_fts5_term(t) for t in raw_terms]
        valid = [t for t in escaped if t]
        if not valid:
            return []
        match_expr = " OR ".join(valid)
        rows = session.execute(
            text(
                """
                SELECT doc_id, bm25(documents_fts) AS rank
                FROM documents_fts
                WHERE documents_fts MATCH :expr
                ORDER BY rank ASC
                LIMIT :limit
                """
            ),
            {"expr": match_expr, "limit": limit},
        )
        return [(int(row[0]), float(row[1])) for row in rows]

    def suggest_surface_terms(self, session: Session, prefix: str, *, limit: int = 8) -> list[str]:
        """Return unstemmed surface terms from FTS5 vocab matching a normalized prefix."""
        cleaned = prefix.strip().lower()
        if not cleaned:
            return []
        escaped = escape_like(cleaned)
        try:
            rows = session.execute(
                text(
                    """
                    SELECT term
                    FROM documents_fts_vocab
                    WHERE term LIKE :pattern ESCAPE '\\'
                    ORDER BY doc DESC, term ASC
                    LIMIT :limit
                    """
                ),
                {"pattern": f"{escaped}%", "limit": limit},
            )
            return [str(row[0]) for row in rows]
        except OperationalError:
            return []

    def count_rows(self, session: Session) -> int:
        """Return number of indexed documents inside documents_fts."""
        val = session.execute(text("SELECT COUNT(*) FROM documents_fts")).scalar()
        return int(val or 0)
