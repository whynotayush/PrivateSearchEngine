"""High-level index lifecycle manager coordinating rebuilds, stats, and verification."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.backends import FullTextBackend, SQLiteFullTextBackend
from app.database.models import Document
from app.database.repositories import DocumentRepository, IndexMetadataRepository
from app.embeddings.vector_store import VectorStore
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.inverted_index import CorpusStats, CustomInvertedIndex, IntegrityReport


class IndexManager:
    """Manages custom inverted index, dialect FTS backend, and vector store synchronization."""

    def __init__(
        self,
        *,
        inverted_index: CustomInvertedIndex,
        fts_index: SQLiteFTS5Index | None = None,
        ft_backend: FullTextBackend | None = None,
        vector_store: VectorStore | None = None,
    ) -> None:
        self.inverted_index = inverted_index
        self.fts_index = fts_index or SQLiteFTS5Index()
        self.ft_backend: FullTextBackend = ft_backend or SQLiteFullTextBackend(self.fts_index)
        self.vector_store = vector_store

    def rebuild_all(self, session: Session) -> CorpusStats:
        """Rebuild both custom inverted index and full-text backend from canonical documents."""
        self.inverted_index.rebuild(session)
        self.ft_backend.rebuild_all(session)
        IndexMetadataRepository(session).set_value("last_rebuild_at", datetime.now(UTC).isoformat())
        if self.vector_store is not None:
            self.vector_store.invalidate_cache()
        return self.inverted_index.get_corpus_stats(session)

    def delete_document(self, session: Session, document_id: int) -> bool:
        """Delete a document, promote earliest child duplicate if any, and clean up indexes."""
        repo = DocumentRepository(session)
        doc = repo.get_by_id(document_id)
        if doc is None:
            return False

        child_duplicates = list(
            session.scalars(
                select(Document)
                .where(Document.is_duplicate_of_id == document_id)
                .order_by(Document.id.asc())
            )
        )
        promoted: Document | None = None
        if child_duplicates:
            promoted = child_duplicates[0]
            promoted.is_duplicate_of_id = None
            if promoted.domain is not None:
                promoted.domain.doc_count += 1
            for extra_dup in child_duplicates[1:]:
                extra_dup.is_duplicate_of_id = promoted.id
            session.flush()

        self.inverted_index.delete_document(session, document_id)
        self.ft_backend.delete_document(session, document_id)
        repo.delete_document(doc)

        if promoted is not None:
            self.inverted_index.index_document(session, promoted)
            domain_host = promoted.domain.host if promoted.domain is not None else ""
            self.ft_backend.index_document(
                session,
                doc_id=promoted.id,
                title=promoted.title,
                headings_text=promoted.headings_text,
                meta_description=promoted.meta_description,
                main_text=promoted.main_text,
                domain_host=domain_host,
            )
        else:
            self.inverted_index.refresh_corpus_metadata(session)

        if self.vector_store is not None:
            self.vector_store.invalidate_cache()
        return True

    def verify_integrity(self, session: Session) -> tuple[IntegrityReport, int]:
        """Verify custom inverted index invariants and FTS backend ID-set parity."""
        report = self.inverted_index.verify_integrity(session)
        fts_ids = self.ft_backend.indexed_doc_ids(session)
        canonical_ids = {
            int(doc_id)
            for doc_id in session.scalars(
                select(Document.id).where(Document.is_duplicate_of_id.is_(None))
            )
        }
        fts_count = len(fts_ids)
        label = "FTS5" if self.ft_backend.dialect_name == "sqlite" else "Full-text"
        extra_issues: list[str] = []
        if fts_count != report.total_documents:
            extra_issues.append(
                f"{label} row count {fts_count} != documents {report.total_documents}"
            )
        if fts_ids != canonical_ids:
            missing = len(canonical_ids - fts_ids)
            stale = len(fts_ids - canonical_ids)
            extra_issues.append(f"{label} ID set mismatch (missing={missing}, stale={stale})")
        if extra_issues:
            report = IntegrityReport(
                ok=False,
                total_documents=report.total_documents,
                metadata_documents=report.metadata_documents,
                avg_doc_length=report.avg_doc_length,
                metadata_avg_doc_length=report.metadata_avg_doc_length,
                vocabulary_terms=report.vocabulary_terms,
                postings_count=report.postings_count,
                issues=(*report.issues, *extra_issues),
            )
        return report, fts_count
