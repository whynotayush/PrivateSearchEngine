"""Custom positional inverted index persisted in SQLite tables."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database.models import Document, Posting, VocabularyTerm
from app.database.repositories import IndexMetadataRepository, escape_like
from app.indexing.tokenizer import TextAnalyzer


@dataclass(frozen=True, slots=True)
class PostingRecord:
    """In-memory view of a term posting for ranking and phrase resolution."""

    term: str
    document_frequency: int
    document_id: int
    term_frequency: int
    title_frequency: int
    headings_frequency: int
    positions: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CorpusStats:
    """Global corpus statistics needed for BM25 ranking."""

    total_documents: int
    avg_doc_length: float
    total_tokens: int
    vocabulary_size: int


@dataclass(frozen=True, slots=True)
class IntegrityReport:
    """Result of inverted index consistency verification."""

    ok: bool
    total_documents: int
    metadata_documents: int
    avg_doc_length: float
    metadata_avg_doc_length: float
    vocabulary_terms: int
    postings_count: int
    issues: tuple[str, ...]


class IndexBackend(Protocol):
    """Protocol implemented by indexing backends (custom inverted index & FTS5)."""

    def index_document(self, session: Session, document: Document) -> None: ...
    def delete_document(self, session: Session, document_id: int) -> None: ...
    def rebuild(self, session: Session) -> None: ...


class CustomInvertedIndex:
    """From-scratch positional inverted index backed by vocabulary_terms & postings tables."""

    def __init__(self, analyzer: TextAnalyzer) -> None:
        self.analyzer = analyzer

    def _remove_document_postings(self, session: Session, document_id: int) -> None:
        existing_postings = list(
            session.scalars(select(Posting).where(Posting.document_id == document_id))
        )
        if not existing_postings:
            return

        term_ids = [p.term_id for p in existing_postings]
        terms_by_id = {
            t.id: t
            for t in session.scalars(select(VocabularyTerm).where(VocabularyTerm.id.in_(term_ids)))
        }
        for posting in existing_postings:
            term_row = terms_by_id.get(posting.term_id)
            if term_row is not None:
                term_row.document_frequency = max(0, term_row.document_frequency - 1)
                removed_ttf = (
                    posting.term_frequency + posting.title_frequency + posting.headings_frequency
                )
                term_row.total_term_frequency = max(0, term_row.total_term_frequency - removed_ttf)
            session.delete(posting)

        session.flush()
        for term_row in terms_by_id.values():
            if term_row.document_frequency <= 0:
                session.delete(term_row)
        session.flush()

    def index_document(self, session: Session, document: Document) -> None:
        """Index or re-index a single document into the custom inverted index."""
        # Remove stale postings first so DF/TTF remain accurate on updates
        self._remove_document_postings(session, document.id)

        if document.is_duplicate_of_id is not None:
            document.token_count = 0
            document.title_token_count = 0
            document.headings_token_count = 0
            self.refresh_corpus_metadata(session)
            return

        doc_lang = document.language
        body_pairs = self.analyzer.tokenize_with_raw_positions(
            document.main_text, language=doc_lang
        )
        title_tokens = self.analyzer.tokenize(document.title, language=doc_lang)
        headings_tokens = self.analyzer.tokenize(document.headings_text, language=doc_lang)

        document.token_count = len(body_pairs)
        document.title_token_count = len(title_tokens)
        document.headings_token_count = len(headings_tokens)

        positions_map: dict[str, list[int]] = defaultdict(list)
        for term, raw_pos in body_pairs:
            positions_map[term].append(raw_pos)

        title_counts = Counter(title_tokens)
        headings_counts = Counter(headings_tokens)
        all_terms = (
            set(positions_map.keys()) | set(title_counts.keys()) | set(headings_counts.keys())
        )

        if all_terms:
            existing_terms = {
                row.term: row
                for row in session.scalars(
                    select(VocabularyTerm).where(VocabularyTerm.term.in_(all_terms))
                )
            }
            new_vocab_rows: list[VocabularyTerm] = []
            for term in sorted(all_terms):
                if term not in existing_terms:
                    vocab_row = VocabularyTerm(
                        term=term,
                        document_frequency=0,
                        total_term_frequency=0,
                    )
                    new_vocab_rows.append(vocab_row)
                    existing_terms[term] = vocab_row
            if new_vocab_rows:
                session.add_all(new_vocab_rows)
                session.flush()

            new_postings: list[Posting] = []
            for term in sorted(all_terms):
                body_positions = positions_map.get(term, [])
                tf_body = len(body_positions)
                tf_title = title_counts.get(term, 0)
                tf_headings = headings_counts.get(term, 0)
                total_doc_tf = tf_body + tf_title + tf_headings

                vocab_row = existing_terms[term]
                vocab_row.document_frequency += 1
                vocab_row.total_term_frequency += total_doc_tf

                new_postings.append(
                    Posting(
                        term_id=vocab_row.id,
                        document_id=document.id,
                        term_frequency=tf_body,
                        title_frequency=tf_title,
                        headings_frequency=tf_headings,
                        positions_json=json.dumps(body_positions),
                    )
                )
            session.add_all(new_postings)

        session.flush()
        self.refresh_corpus_metadata(session)

    def delete_document(self, session: Session, document_id: int) -> None:
        """Delete a document's postings and refresh corpus metadata."""
        self._remove_document_postings(session, document_id)
        self.refresh_corpus_metadata(session)

    def rebuild(self, session: Session) -> None:
        """Drop all inverted index postings and rebuild cleanly from stored documents."""
        session.execute(delete(Posting))
        session.execute(delete(VocabularyTerm))
        session.flush()

        docs = list(
            session.scalars(
                select(Document)
                .where(Document.is_duplicate_of_id.is_(None))
                .order_by(Document.id.asc())
            )
        )

        # Accumulate in-memory first for fast bulk persistence
        vocab_df: Counter[str] = Counter()
        vocab_ttf: Counter[str] = Counter()
        doc_term_rows: list[tuple[int, str, int, int, int, str]] = []

        for doc in docs:
            doc_lang = doc.language
            body_pairs = self.analyzer.tokenize_with_raw_positions(doc.main_text, language=doc_lang)
            title_tokens = self.analyzer.tokenize(doc.title, language=doc_lang)
            headings_tokens = self.analyzer.tokenize(doc.headings_text, language=doc_lang)

            doc.token_count = len(body_pairs)
            doc.title_token_count = len(title_tokens)
            doc.headings_token_count = len(headings_tokens)

            positions_map: dict[str, list[int]] = defaultdict(list)
            for term, raw_pos in body_pairs:
                positions_map[term].append(raw_pos)

            title_counts = Counter(title_tokens)
            headings_counts = Counter(headings_tokens)
            all_terms = (
                set(positions_map.keys()) | set(title_counts.keys()) | set(headings_counts.keys())
            )
            for term in all_terms:
                body_pos = positions_map.get(term, [])
                tf_body = len(body_pos)
                tf_title = title_counts.get(term, 0)
                tf_headings = headings_counts.get(term, 0)
                vocab_df[term] += 1
                vocab_ttf[term] += tf_body + tf_title + tf_headings
                doc_term_rows.append(
                    (
                        doc.id,
                        term,
                        tf_body,
                        tf_title,
                        tf_headings,
                        json.dumps(body_pos),
                    )
                )

        vocab_objects = [
            VocabularyTerm(
                term=term,
                document_frequency=vocab_df[term],
                total_term_frequency=vocab_ttf[term],
            )
            for term in sorted(vocab_df.keys())
        ]
        session.add_all(vocab_objects)
        session.flush()

        term_to_id = {v.term: v.id for v in vocab_objects}
        posting_objects = [
            Posting(
                term_id=term_to_id[term],
                document_id=doc_id,
                term_frequency=tf_body,
                title_frequency=tf_title,
                headings_frequency=tf_headings,
                positions_json=pos_json,
            )
            for doc_id, term, tf_body, tf_title, tf_headings, pos_json in doc_term_rows
        ]
        session.add_all(posting_objects)
        session.flush()
        self.refresh_corpus_metadata(session)

    def refresh_corpus_metadata(self, session: Session) -> CorpusStats:
        """Recompute and persist corpus document count, avgdl, total tokens, and vocab size."""
        stats_row = session.execute(
            select(
                func.count(Document.id),
                func.coalesce(func.sum(Document.token_count), 0),
                func.coalesce(func.avg(Document.token_count), 0.0),
            ).where(Document.is_duplicate_of_id.is_(None))
        ).one()

        total_docs = int(stats_row[0] or 0)
        total_tokens = int(stats_row[1] or 0)
        avg_dl = float(stats_row[2] or 0.0) if total_docs > 0 else 0.0
        vocab_size = int(session.scalar(select(func.count(VocabularyTerm.id))) or 0)

        meta = IndexMetadataRepository(session)
        meta.set_value("total_documents", total_docs)
        meta.set_value("total_tokens", total_tokens)
        meta.set_value("avg_doc_length", round(avg_dl, 6))
        meta.set_value("vocabulary_size", vocab_size)

        return CorpusStats(
            total_documents=total_docs,
            avg_doc_length=avg_dl,
            total_tokens=total_tokens,
            vocabulary_size=vocab_size,
        )

    def get_corpus_stats(self, session: Session) -> CorpusStats:
        """Return persisted corpus stats, computing live if metadata is uninitialized."""
        meta = IndexMetadataRepository(session)
        total_docs = meta.get_value("total_documents")
        avg_dl = meta.get_value("avg_doc_length")
        total_tokens = meta.get_value("total_tokens")
        vocab_size = meta.get_value("vocabulary_size")
        if (
            isinstance(total_docs, int)
            and isinstance(avg_dl, (int, float))
            and isinstance(total_tokens, int)
            and isinstance(vocab_size, int)
        ):
            return CorpusStats(
                total_documents=total_docs,
                avg_doc_length=float(avg_dl),
                total_tokens=total_tokens,
                vocabulary_size=vocab_size,
            )
        return self.refresh_corpus_metadata(session)

    def lookup_postings(
        self,
        session: Session,
        exact_terms: set[str],
        prefix_terms: set[str] | None = None,
        *,
        include_positions: bool = True,
    ) -> dict[str, list[PostingRecord]]:
        """Retrieve posting lists for exact terms and optional prefix patterns."""
        if not exact_terms and not prefix_terms:
            return {}

        matched_vocab: dict[int, VocabularyTerm] = {}
        if exact_terms:
            for vt in session.scalars(
                select(VocabularyTerm).where(VocabularyTerm.term.in_(exact_terms))
            ):
                matched_vocab[vt.id] = vt

        if prefix_terms:
            for prefix in prefix_terms:
                raw_prefix = prefix.strip()
                if not raw_prefix:
                    continue
                escaped_raw = escape_like(raw_prefix)
                hits = list(
                    session.scalars(
                        select(VocabularyTerm)
                        .where(VocabularyTerm.term.like(f"{escaped_raw}%", escape="\\"))
                        .order_by(
                            VocabularyTerm.document_frequency.desc(), VocabularyTerm.term.asc()
                        )
                        .limit(50)
                    )
                )
                if not hits and self.analyzer.enable_stemming:
                    stemmed_prefix = self.analyzer.normalize_term(raw_prefix, apply_stemming=True)
                    if stemmed_prefix and stemmed_prefix != raw_prefix:
                        escaped_stem = escape_like(stemmed_prefix)
                        hits = list(
                            session.scalars(
                                select(VocabularyTerm)
                                .where(VocabularyTerm.term.like(f"{escaped_stem}%", escape="\\"))
                                .order_by(
                                    VocabularyTerm.document_frequency.desc(),
                                    VocabularyTerm.term.asc(),
                                )
                                .limit(50)
                            )
                        )
                for vt in hits:
                    matched_vocab[vt.id] = vt

        if not matched_vocab:
            return {}

        result: dict[str, list[PostingRecord]] = defaultdict(list)
        if include_positions:
            postings = session.execute(
                select(
                    Posting.term_id,
                    Posting.document_id,
                    Posting.term_frequency,
                    Posting.title_frequency,
                    Posting.headings_frequency,
                    Posting.positions_json,
                ).where(Posting.term_id.in_(matched_vocab.keys()))
            )
            for term_id, doc_id, tf_body, tf_title, tf_head, pos_json in postings:
                vt = matched_vocab[term_id]
                result[vt.term].append(
                    PostingRecord(
                        term=vt.term,
                        document_frequency=vt.document_frequency,
                        document_id=doc_id,
                        term_frequency=tf_body,
                        title_frequency=tf_title,
                        headings_frequency=tf_head,
                        positions=tuple(json.loads(pos_json)),
                    )
                )
        else:
            postings_fast = session.execute(
                select(
                    Posting.term_id,
                    Posting.document_id,
                    Posting.term_frequency,
                    Posting.title_frequency,
                    Posting.headings_frequency,
                ).where(Posting.term_id.in_(matched_vocab.keys()))
            )
            for term_id, doc_id, tf_body, tf_title, tf_head in postings_fast:
                vt = matched_vocab[term_id]
                result[vt.term].append(
                    PostingRecord(
                        term=vt.term,
                        document_frequency=vt.document_frequency,
                        document_id=doc_id,
                        term_frequency=tf_body,
                        title_frequency=tf_title,
                        headings_frequency=tf_head,
                        positions=(),
                    )
                )
        return dict(result)

    def suggest_terms(self, session: Session, prefix: str, limit: int = 8) -> list[str]:
        """Return most frequent indexed terms matching normalized prefix."""
        normalized_prefix = self.analyzer.normalize_term(prefix, apply_stemming=False)
        if not normalized_prefix:
            return []
        escaped = escape_like(normalized_prefix)
        stmt = (
            select(VocabularyTerm.term)
            .where(VocabularyTerm.term.like(f"{escaped}%", escape="\\"))
            .order_by(VocabularyTerm.document_frequency.desc(), VocabularyTerm.term.asc())
            .limit(limit)
        )
        return list(session.scalars(stmt))

    def verify_integrity(self, session: Session) -> IntegrityReport:
        """Audit consistency across documents, vocabulary_terms, postings, and metadata."""
        issues: list[str] = []
        actual_stats = session.execute(
            select(
                func.count(Document.id),
                func.coalesce(func.sum(Document.token_count), 0),
                func.coalesce(func.avg(Document.token_count), 0.0),
            ).where(Document.is_duplicate_of_id.is_(None))
        ).one()
        actual_docs = int(actual_stats[0] or 0)
        actual_tokens = int(actual_stats[1] or 0)
        actual_avg = float(actual_stats[2] or 0.0) if actual_docs > 0 else 0.0
        meta = IndexMetadataRepository(session)
        meta_docs_raw = meta.get_value("total_documents", -1)
        meta_tokens_raw = meta.get_value("total_tokens", -1)
        meta_avg_raw = meta.get_value("avg_doc_length", -1.0)
        meta_docs = meta_docs_raw if isinstance(meta_docs_raw, int) else -1
        meta_tokens = meta_tokens_raw if isinstance(meta_tokens_raw, int) else -1
        meta_avg = float(meta_avg_raw) if isinstance(meta_avg_raw, (int, float)) else -1.0

        if meta_docs != actual_docs:
            issues.append(f"Metadata total_documents={meta_docs} != actual {actual_docs}")
        if meta_tokens != actual_tokens:
            issues.append(f"Metadata total_tokens={meta_tokens} != actual {actual_tokens}")
        if actual_docs > 0 and abs(meta_avg - actual_avg) > 0.01:
            issues.append(f"Metadata avg_doc_length={meta_avg:.4f} != actual {actual_avg:.4f}")

        # Verify DF & TTF per vocabulary term
        posting_aggs = {
            row[0]: (int(row[1]), int(row[2]))
            for row in session.execute(
                select(
                    Posting.term_id,
                    func.count(Posting.document_id),
                    func.coalesce(
                        func.sum(
                            Posting.term_frequency
                            + Posting.title_frequency
                            + Posting.headings_frequency
                        ),
                        0,
                    ),
                ).group_by(Posting.term_id)
            )
        }
        vocab_rows = list(session.scalars(select(VocabularyTerm)))
        for vt in vocab_rows:
            actual_df, actual_ttf = posting_aggs.get(vt.id, (0, 0))
            if vt.document_frequency != actual_df:
                issues.append(
                    f"Term '{vt.term}' DF={vt.document_frequency} != "
                    f"actual postings count {actual_df}"
                )
            if vt.total_term_frequency != actual_ttf:
                issues.append(
                    f"Term '{vt.term}' TTF={vt.total_term_frequency} != actual sum {actual_ttf}"
                )
            if actual_df == 0:
                issues.append(f"Vocabulary term '{vt.term}' has zero postings")

        meta_vocab_raw = meta.get_value("vocabulary_size")
        if isinstance(meta_vocab_raw, int) and meta_vocab_raw != len(vocab_rows):
            issues.append(f"Metadata vocabulary_size={meta_vocab_raw} != actual {len(vocab_rows)}")

        postings_count = int(session.scalar(select(func.count(Posting.document_id))) or 0)
        return IntegrityReport(
            ok=len(issues) == 0,
            total_documents=actual_docs,
            metadata_documents=meta_docs,
            avg_doc_length=actual_avg,
            metadata_avg_doc_length=meta_avg,
            vocabulary_terms=len(vocab_rows),
            postings_count=postings_count,
            issues=tuple(issues),
        )
