"""Document inspection (public) and administrative deletion endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, status

from app.api.dependencies import AdminAuthDep, ContainerDep, ReadAuthDep
from app.database.repositories import DocumentRepository
from app.schemas.api import (
    DocumentDetailSchema,
    DocumentHeadingSchema,
    ImageMetadataSchema,
    KnowledgeEntitySchema,
)
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/{document_id}", response_model=DocumentDetailSchema)
def get_document(
    document_id: int,
    container: ContainerDep,
    principal: ReadAuthDep,
) -> DocumentDetailSchema:
    """Inspect indexed metadata and extracted text for a specific document ID."""
    with container.db.session() as session:
        doc = DocumentRepository(session).get_by_id(document_id)
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document {document_id} not found.",
            )
        if (
            container.settings.deployment_mode == "multi_user"
            and doc.owner_id is not None
            and doc.owner_id != principal.owner_id
            and "admin" not in principal.scopes
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document {document_id} not found.",
            )
        domain_host = doc.domain.host if doc.domain is not None else ""
        raw_headings = json.loads(doc.headings_json or "[]")
        headings = [
            DocumentHeadingSchema(level=int(h["level"]), text=str(h["text"]))
            for h in raw_headings
            if isinstance(h, dict) and "level" in h and "text" in h
        ]
        try:
            raw_entities = json.loads(getattr(doc, "entities_json", "[]") or "[]")
            entities = [
                KnowledgeEntitySchema.model_validate(e)
                for e in raw_entities
                if isinstance(e, dict) and e.get("name")
            ]
        except Exception:
            entities = []
        try:
            raw_images = json.loads(getattr(doc, "images_json", "[]") or "[]")
            images = [
                ImageMetadataSchema.model_validate(img)
                for img in raw_images
                if isinstance(img, dict) and img.get("image_url")
            ]
        except Exception:
            images = []
        try:
            raw_syms = json.loads(getattr(doc, "code_symbols_json", "[]") or "[]")
            code_symbols = [str(s) for s in raw_syms if isinstance(s, str)]
        except Exception:
            code_symbols = []
        return DocumentDetailSchema(
            id=doc.id,
            url=doc.url,
            normalized_url=doc.normalized_url,
            canonical_url=doc.canonical_url,
            domain=domain_host,
            title=doc.title,
            meta_description=doc.meta_description,
            main_text=doc.main_text,
            headings=headings,
            language=doc.language,
            author=doc.author,
            publisher=doc.publisher,
            doc_type=doc.doc_type or "web",
            file_type=doc.file_type,
            programming_lang=doc.programming_lang,
            source_id=doc.source_id,
            collection_id=doc.collection_id,
            content_hash=doc.content_hash or "",
            published_at=doc.published_at,
            http_status=doc.http_status,
            word_count=doc.word_count,
            token_count=doc.token_count,
            is_duplicate_of_id=doc.is_duplicate_of_id,
            is_cached_extract=True,
            entities=entities,
            images=images,
            code_symbols=code_symbols,
            crawled_at=doc.crawled_at,
            indexed_at=doc.indexed_at,
        )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: int,
    request: Request,
    container: ContainerDep,
    _: AdminAuthDep,
) -> None:
    """Delete a document from storage, custom inverted index, and full-text backend (admin only)."""
    with container.ingest_lock, container.db.session() as session:
        deleted = container.index_manager.delete_document(session, document_id)
        if deleted:
            record_audit_event(
                session,
                action="document_delete",
                target=f"document:{document_id}",
                actor_token=extract_actor_token(request.headers),
            )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document {document_id} not found.",
        )
    container.bump_corpus_revision()
