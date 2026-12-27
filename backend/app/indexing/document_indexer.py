"""Transactional document persistence, deduplication check, and dual-index synchronization."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.crawler.url_normalizer import extract_host, normalize_url
from app.database.backends import FullTextBackend, SQLiteFullTextBackend
from app.database.models import Document, DocumentEmbedding, Domain
from app.database.repositories import DocumentRepository, DomainRepository
from app.embeddings.vector_store import VectorStore
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.language_profiles import detect_language_from_text
from app.parser.deduplication import is_near_duplicate
from app.parser.html_parser import ParsedPage


class DocumentIndexer:
    """Persists parsed pages with duplicate detection and keeps custom + dialect FTS synced."""

    def __init__(
        self,
        *,
        inverted_index: CustomInvertedIndex,
        fts_index: SQLiteFTS5Index | None = None,
        ft_backend: FullTextBackend | None = None,
        vector_store: VectorStore | None = None,
        simhash_max_distance: int = 5,
    ) -> None:
        self.inverted_index = inverted_index
        self.fts_index = fts_index or SQLiteFTS5Index()
        self.ft_backend: FullTextBackend = ft_backend or SQLiteFullTextBackend(self.fts_index)
        self.vector_store = vector_store
        self.simhash_max_distance = simhash_max_distance

    def index_parsed_page(
        self,
        session: Session,
        page: ParsedPage,
        *,
        http_status: int = 200,
        domain_id: int | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        doc_type: str = "web",
        source_id: int | None = None,
        collection_id: int | None = None,
        file_type: str | None = None,
        programming_lang: str | None = None,
        publisher: str | None = None,
        owner_id: str | None = None,
    ) -> Document:
        """Persist or update a parsed document and index it if non-duplicate."""
        doc_repo = DocumentRepository(session)
        domain_repo = DomainRepository(session)

        norm_url = normalize_url(page.url)
        host = extract_host(norm_url)
        domain: Domain | None = session.get(Domain, domain_id) if domain_id is not None else None
        if domain is None or domain.host != host:
            domain = domain_repo.get_or_create(host)

        existing = doc_repo.get_by_normalized_url(norm_url)
        now = datetime.now(UTC)

        # Auto-detect language only when HTML metadata did not supply one
        resolved_lang = page.language or detect_language_from_text(page.main_text or page.title)

        duplicate_of_id: int | None = None
        exact_match = doc_repo.find_by_content_hash(page.content_hash, owner_id=owner_id)
        if exact_match is not None and (existing is None or exact_match.id != existing.id):
            duplicate_of_id = exact_match.id
        else:
            exclude_id = existing.id if existing is not None else None
            for cand_id, cand_simhash in doc_repo.list_canonical_simhashes(
                exclude_doc_id=exclude_id, owner_id=owner_id
            ):
                if is_near_duplicate(
                    page.simhash, cand_simhash, max_distance=self.simhash_max_distance
                ):
                    duplicate_of_id = cand_id
                    break

        entities_serialized = json.dumps(list(page.entities), ensure_ascii=False)
        images_serialized = json.dumps(list(page.images), ensure_ascii=False)
        symbols_serialized = json.dumps(list(page.code_symbols), ensure_ascii=False)
        resolved_prog_lang = programming_lang or page.programming_lang

        headings_serialized = json.dumps(
            [{"level": h.level, "text": h.text} for h in page.headings], ensure_ascii=False
        )
        normalized_links: list[str] = []
        seen_links: set[str] = set()
        for raw_link in page.links[:200]:
            try:
                nlink = normalize_url(raw_link, base_url=page.url)
            except ValueError:
                continue
            if nlink not in seen_links:
                seen_links.add(nlink)
                normalized_links.append(nlink)
        links_serialized = json.dumps(normalized_links, ensure_ascii=False)
        normalized_anchors: dict[str, str] = {}
        allowed_link_set = set(normalized_links)
        for raw_href, raw_anchor in page.link_anchors:
            if not raw_anchor:
                continue
            try:
                nhref = normalize_url(raw_href, base_url=page.url)
            except ValueError:
                continue
            if nhref in allowed_link_set and nhref not in normalized_anchors:
                normalized_anchors[nhref] = raw_anchor[:160]
        anchors_serialized = json.dumps(normalized_anchors, ensure_ascii=False)

        content_changed = False
        if existing is None:
            doc = Document(
                url=page.url,
                normalized_url=norm_url,
                canonical_url=page.canonical_url,
                domain_id=domain.id,
                title=page.title,
                meta_description=page.meta_description,
                main_text=page.main_text,
                headings_json=headings_serialized,
                headings_text=page.headings_text,
                language=resolved_lang,
                author=page.author,
                published_at=page.published_at,
                http_status=http_status,
                etag=etag,
                last_modified=last_modified,
                content_hash=page.content_hash,
                simhash=page.simhash,
                is_duplicate_of_id=duplicate_of_id,
                word_count=page.word_count,
                outgoing_links_json=links_serialized,
                outgoing_link_anchors_json=anchors_serialized,
                doc_type=doc_type,
                source_id=source_id,
                collection_id=collection_id,
                file_type=file_type,
                programming_lang=resolved_prog_lang,
                publisher=publisher,
                owner_id=owner_id,
                entities_json=entities_serialized,
                images_json=images_serialized,
                code_symbols_json=symbols_serialized,
                crawled_at=now,
                indexed_at=now,
            )
            doc_repo.upsert(doc)
            if duplicate_of_id is None:
                domain.doc_count += 1
        else:
            was_canonical = existing.is_duplicate_of_id is None
            content_changed = existing.content_hash != page.content_hash
            existing.url = page.url
            existing.canonical_url = page.canonical_url
            existing.title = page.title
            existing.meta_description = page.meta_description
            existing.main_text = page.main_text
            existing.headings_json = headings_serialized
            existing.headings_text = page.headings_text
            existing.language = resolved_lang
            existing.author = page.author
            existing.published_at = page.published_at
            existing.http_status = http_status
            existing.etag = etag
            existing.last_modified = last_modified
            existing.content_hash = page.content_hash
            existing.simhash = page.simhash
            existing.is_duplicate_of_id = duplicate_of_id
            existing.word_count = page.word_count
            existing.outgoing_links_json = links_serialized
            existing.outgoing_link_anchors_json = anchors_serialized
            existing.doc_type = doc_type
            if source_id is not None:
                existing.source_id = source_id
            if collection_id is not None:
                existing.collection_id = collection_id
            if file_type is not None:
                existing.file_type = file_type
            if resolved_prog_lang is not None:
                existing.programming_lang = resolved_prog_lang
            if publisher is not None:
                existing.publisher = publisher
            if owner_id is not None:
                existing.owner_id = owner_id
            existing.entities_json = entities_serialized
            existing.images_json = images_serialized
            existing.code_symbols_json = symbols_serialized
            existing.crawled_at = now
            existing.indexed_at = now
            doc = existing
            if was_canonical and duplicate_of_id is not None:
                if domain.doc_count > 0:
                    domain.doc_count -= 1
                session.execute(
                    update(Document)
                    .where(Document.is_duplicate_of_id == doc.id)
                    .values(is_duplicate_of_id=duplicate_of_id)
                )
            elif not was_canonical and duplicate_of_id is None:
                domain.doc_count += 1

        domain.last_crawled_at = now
        if existing is not None and (duplicate_of_id is not None or content_changed):
            session.execute(
                delete(DocumentEmbedding).where(DocumentEmbedding.document_id == doc.id)
            )
            if self.vector_store is not None:
                self.vector_store.invalidate_cache()
        session.flush()

        self.inverted_index.index_document(session, doc)
        self.ft_backend.index_document(
            session,
            doc_id=doc.id,
            title=doc.title,
            headings_text=doc.headings_text,
            meta_description=doc.meta_description,
            main_text=doc.main_text,
            domain_host=domain.host,
        )
        session.flush()
        return doc
