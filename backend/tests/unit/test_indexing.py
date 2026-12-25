"""Unit tests for text analysis, Porter stemming, custom inverted index, and FTS5 sync."""

from __future__ import annotations

from sqlalchemy import select

from app.database.models import VocabularyTerm
from app.database.session import DatabaseManager
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.index_manager import IndexManager
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.stemmer import porter_stem
from app.indexing.tokenizer import TextAnalyzer
from app.parser.html_parser import parse_html_document


def test_tokenizer_normalization_stopwords_and_stemming() -> None:
    assert porter_stem("running") == "run"
    assert porter_stem("caresses") == "caress"
    assert porter_stem("relational") == "relat"

    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True, fold_accents=True)
    tokens = analyzer.tokenize("Café systems are running rapidly on the distributed engines!")
    assert "cafe" in tokens
    assert "system" in tokens
    assert "run" in tokens
    assert "are" not in tokens
    assert "the" not in tokens

    unstemmed = TextAnalyzer(enable_stemming=False, remove_stopwords=False)
    assert unstemmed.tokenize("The running engines") == ["the", "running", "engines"]


def test_inverted_index_lifecycle_update_delete_rebuild_and_integrity(
    db_manager: DatabaseManager,
) -> None:
    analyzer = TextAnalyzer(enable_stemming=True, remove_stopwords=True)
    inv = CustomInvertedIndex(analyzer)
    fts = SQLiteFTS5Index()
    indexer = DocumentIndexer(inverted_index=inv, fts_index=fts)
    manager = IndexManager(inverted_index=inv, fts_index=fts)

    page1 = parse_html_document(
        "<html><head><title>Rust Engines</title></head>"
        "<body><p>Rust builds fast search engines.</p></body></html>",
        base_url="https://docs.example.org/rust",
    )
    page2 = parse_html_document(
        "<html><head><title>Python Engines</title></head>"
        "<body><p>Python powers clean retrieval engines.</p></body></html>",
        base_url="https://docs.example.org/python",
    )

    with db_manager.session() as session:
        d1 = indexer.index_parsed_page(session, page1)
        d2 = indexer.index_parsed_page(session, page2)
        d1_id, d2_id = d1.id, d2.id

        report, fts_count = manager.verify_integrity(session)
        assert report.ok is True
        assert report.total_documents == 2
        assert fts_count == 2

        eng_term = session.scalar(
            select(VocabularyTerm).where(VocabularyTerm.term == analyzer.normalize_term("engines"))
        )
        assert eng_term is not None
        assert eng_term.document_frequency == 2

    # Re-index doc 1 with completely changed text and ensure stale DF/TTF are decremented cleanly
    updated_page1 = parse_html_document(
        "<html><head><title>Go Tools</title></head>"
        "<body><p>Go builds CLI tooling.</p></body></html>",
        base_url="https://docs.example.org/rust",
    )
    with db_manager.session() as session:
        indexer.index_parsed_page(session, updated_page1)
        report, fts_count = manager.verify_integrity(session)
        assert report.ok is True
        assert report.total_documents == 2
        assert fts_count == 2

        rust_term = session.scalar(
            select(VocabularyTerm).where(VocabularyTerm.term == analyzer.normalize_term("rust"))
        )
        assert rust_term is None
        eng_term = session.scalar(
            select(VocabularyTerm).where(VocabularyTerm.term == analyzer.normalize_term("engines"))
        )
        assert eng_term is not None
        assert eng_term.document_frequency == 1

    # Delete doc 2, rebuild index, and verify FTS5 + inverted index stay in sync
    with db_manager.session() as session:
        assert manager.delete_document(session, d2_id) is True
        stats = manager.rebuild_all(session)
        assert stats.total_documents == 1
        report, fts_count = manager.verify_integrity(session)
        assert report.ok is True
        assert fts_count == 1
        assert d1_id != d2_id
