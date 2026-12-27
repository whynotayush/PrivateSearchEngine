"""Document embedding generation, caching, and model-change reindexing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Document, DocumentEmbedding
from app.database.repositories import IndexMetadataRepository
from app.embeddings.model_manager import ModelManager, l2_normalize_vector


@dataclass(frozen=True, slots=True)
class ReindexEmbeddingsReport:
    """Summary of an embedding generation/reindex pass."""

    processed: int
    skipped_cached: int
    total_vectors: int
    model_name: str
    model_version: str


class EmbeddingGenerator:
    """Generates and caches L2-normalized document embeddings keyed by content hash & model."""

    def __init__(self, model_manager: ModelManager) -> None:
        self.model_manager = model_manager

    @staticmethod
    def _document_embedding_text(doc: Document) -> str:
        parts = [
            doc.title.strip(),
            doc.headings_text.strip(),
            doc.meta_description.strip(),
            doc.main_text[:4000].strip(),
        ]
        return "\n".join(p for p in parts if p)

    def ensure_document_embedding(
        self, session: Session, doc: Document, *, force: bool = False
    ) -> bool:
        """Compute and persist embedding for one document when enabled and uncached."""
        status = self.model_manager.status()
        if not status.enabled or not status.available or doc.is_duplicate_of_id is not None:
            return False

        existing = session.get(DocumentEmbedding, doc.id)
        if (
            not force
            and existing is not None
            and existing.model_name == status.model_name
            and existing.model_version == status.model_version
            and existing.content_hash == doc.content_hash
        ):
            return False

        text_payload = self._document_embedding_text(doc)
        if not text_payload:
            return False

        vec = l2_normalize_vector(self.model_manager.provider.embed_texts([text_payload])[0])
        blob = vec.astype(np.float32).tobytes()
        norm = float(np.linalg.norm(vec))

        if existing is None:
            session.add(
                DocumentEmbedding(
                    document_id=doc.id,
                    model_name=status.model_name,
                    model_version=status.model_version,
                    dimensions=int(vec.shape[0]),
                    content_hash=doc.content_hash,
                    embedding_blob=blob,
                    norm=norm,
                )
            )
        else:
            existing.model_name = status.model_name
            existing.model_version = status.model_version
            existing.dimensions = int(vec.shape[0])
            existing.content_hash = doc.content_hash
            existing.embedding_blob = blob
            existing.norm = norm
            existing.created_at = datetime.now(UTC)
        meta = IndexMetadataRepository(session)
        rev_raw = meta.get_value("embeddings_revision", 0)
        rev = rev_raw if isinstance(rev_raw, int) else 0
        meta.set_value("embeddings_revision", rev + 1)
        session.flush()
        return True

    def reindex_all(
        self, session: Session, *, force: bool = False, batch_size: int = 32
    ) -> ReindexEmbeddingsReport:
        """Generate or refresh embeddings for all canonical documents, detecting model changes."""
        status = self.model_manager.status()
        if not status.enabled or not status.available:
            raise RuntimeError(status.reason or "Embedding provider is not available")

        docs = list(
            session.scalars(
                select(Document)
                .where(Document.is_duplicate_of_id.is_(None))
                .order_by(Document.id.asc())
            )
        )
        existing_map = {emb.document_id: emb for emb in session.scalars(select(DocumentEmbedding))}

        to_embed: list[Document] = []
        skipped_cached = 0
        for doc in docs:
            emb = existing_map.get(doc.id)
            if (
                not force
                and emb is not None
                and emb.model_name == status.model_name
                and emb.model_version == status.model_version
                and emb.content_hash == doc.content_hash
            ):
                skipped_cached += 1
            else:
                if self._document_embedding_text(doc):
                    to_embed.append(doc)

        processed = 0
        for start in range(0, len(to_embed), batch_size):
            batch = to_embed[start : start + batch_size]
            texts = [self._document_embedding_text(d) for d in batch]
            matrix = self.model_manager.provider.embed_texts(texts)
            for idx, doc in enumerate(batch):
                vec = l2_normalize_vector(matrix[idx])
                blob = vec.astype(np.float32).tobytes()
                norm = float(np.linalg.norm(vec))
                emb = existing_map.get(doc.id)
                if emb is None:
                    session.add(
                        DocumentEmbedding(
                            document_id=doc.id,
                            model_name=status.model_name,
                            model_version=status.model_version,
                            dimensions=int(vec.shape[0]),
                            content_hash=doc.content_hash,
                            embedding_blob=blob,
                            norm=norm,
                        )
                    )
                else:
                    emb.model_name = status.model_name
                    emb.model_version = status.model_version
                    emb.dimensions = int(vec.shape[0])
                    emb.content_hash = doc.content_hash
                    emb.embedding_blob = blob
                    emb.norm = norm
                    emb.created_at = datetime.now(UTC)
                processed += 1

        session.flush()
        meta = IndexMetadataRepository(session)
        rev_raw = meta.get_value("embeddings_revision", 0)
        rev = rev_raw if isinstance(rev_raw, int) else 0
        meta.set_value("embeddings_revision", rev + 1)
        meta.set_value(
            "embedding_model",
            {
                "model_name": status.model_name,
                "model_version": status.model_version,
                "dimensions": status.dimensions,
            },
        )
        total_vectors = len(
            list(
                session.scalars(
                    select(DocumentEmbedding.document_id).where(
                        DocumentEmbedding.model_name == status.model_name,
                        DocumentEmbedding.model_version == status.model_version,
                    )
                )
            )
        )
        return ReindexEmbeddingsReport(
            processed=processed,
            skipped_cached=skipped_cached,
            total_vectors=total_vectors,
            model_name=status.model_name,
            model_version=status.model_version,
        )
