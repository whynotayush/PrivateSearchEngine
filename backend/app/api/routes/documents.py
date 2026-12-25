"""Document inspection (public) and administrative deletion endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, status

from app.api.dependencies import AdminAuthDep, ContainerDep
from app.database.repositories import DocumentRepository
from app.schemas.api import DocumentDetailSchema, DocumentHeadingSchema
from app.services.audit import extract_actor_token, record_audit_event

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/{document_id}", response_model=DocumentDetailSchema)
def get_document(document_id: int, container: ContainerDep) -> DocumentDetailSchema:
    """Inspect indexed metadata and extracted text for a specific document ID."""
    with container.db.session() as session:
        doc = DocumentRepository(session).get_by_id(document_id)
        if doc is None:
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
            published_at=doc.published_at,
            http_status=doc.http_status,
            word_count=doc.word_count,
            token_count=doc.token_count,
            is_duplicate_of_id=doc.is_duplicate_of_id,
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
    """Delete a document from storage, custom inverted index, and SQLite FTS5 (admin only)."""
    with container.db.session() as session:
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
