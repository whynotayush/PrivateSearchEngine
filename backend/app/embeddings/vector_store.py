"""Configurable SQLite + NumPy vector index abstraction with cached matrix cosine similarity."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import DocumentEmbedding
from app.database.repositories import IndexMetadataRepository
from app.embeddings.ann_index import IVFFlatIndex
from app.embeddings.model_manager import l2_normalize_vector


@dataclass(frozen=True, slots=True)
class VectorMatch:
    """Single vector similarity hit."""

    document_id: int
    similarity: float


class VectorStore:
    """SQLite-backed vector store with in-memory normalized matrix cache for cosine search."""

    def __init__(self, *, ann_threshold: int = 512) -> None:
        self._lock = Lock()
        self.ann_threshold = ann_threshold
        self._cache_signature: tuple[str, str, int, int, str | None, int] | None = None
        self._cached_doc_ids: list[int] = []
        self._cached_id_to_row: dict[int, int] = {}
        self._cached_matrix: NDArray[np.float32] | None = None
        self._cached_ann: IVFFlatIndex | None = None

    def invalidate_cache(self) -> None:
        """Clear cached normalized embedding matrix and ANN index."""
        with self._lock:
            self._cache_signature = None
            self._cached_doc_ids = []
            self._cached_id_to_row = {}
            self._cached_matrix = None
            self._cached_ann = None

    def _get_or_load_matrix(
        self,
        session: Session,
        *,
        model_name: str,
        model_version: str,
        dimensions: int,
    ) -> tuple[list[int], dict[int, int], NDArray[np.float32] | None]:
        agg = session.execute(
            select(
                func.count(DocumentEmbedding.document_id),
                func.max(DocumentEmbedding.created_at),
            ).where(
                DocumentEmbedding.model_name == model_name,
                DocumentEmbedding.model_version == model_version,
                DocumentEmbedding.dimensions == dimensions,
            )
        ).one()
        row_count = int(agg[0] or 0)
        max_ts = agg[1].isoformat() if agg[1] is not None else None
        rev_raw = IndexMetadataRepository(session).get_value("embeddings_revision", 0)
        revision = rev_raw if isinstance(rev_raw, int) else 0
        signature = (model_name, model_version, dimensions, row_count, max_ts, revision)

        with self._lock:
            if self._cache_signature == signature and self._cached_matrix is not None:
                return self._cached_doc_ids, self._cached_id_to_row, self._cached_matrix

        if row_count == 0:
            return [], {}, None

        rows = list(
            session.execute(
                select(DocumentEmbedding.document_id, DocumentEmbedding.embedding_blob)
                .where(
                    DocumentEmbedding.model_name == model_name,
                    DocumentEmbedding.model_version == model_version,
                    DocumentEmbedding.dimensions == dimensions,
                )
                .order_by(DocumentEmbedding.document_id.asc())
            )
        )
        if not rows:
            return [], {}, None

        doc_ids: list[int] = []
        raw_vecs: list[np.ndarray] = []
        expected_bytes = dimensions * 4
        for r in rows:
            blob = bytes(r[1]) if r[1] is not None else b""
            if len(blob) != expected_bytes:
                continue
            vec = np.frombuffer(blob, dtype=np.float32)
            if not np.all(np.isfinite(vec)):
                continue
            doc_ids.append(int(r[0]))
            raw_vecs.append(vec)
        if not doc_ids:
            return [], {}, None
        id_to_row = {doc_id: idx for idx, doc_id in enumerate(doc_ids)}
        vectors = np.vstack(raw_vecs)
        norms = np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), np.float32(1e-12))
        normed_matrix = (vectors / norms).astype(np.float32)

        ann_idx: IVFFlatIndex | None = None
        if len(doc_ids) >= self.ann_threshold:
            ann_idx = IVFFlatIndex.build(doc_ids, normed_matrix)

        with self._lock:
            self._cache_signature = signature
            self._cached_doc_ids = doc_ids
            self._cached_id_to_row = id_to_row
            self._cached_matrix = normed_matrix
            self._cached_ann = ann_idx

        return doc_ids, id_to_row, normed_matrix

    def search_similar(
        self,
        session: Session,
        *,
        query_vector: NDArray[np.float32],
        model_name: str,
        model_version: str,
        candidate_doc_ids: set[int] | None = None,
        top_k: int = 50,
        min_similarity: float = 0.0,
    ) -> list[VectorMatch]:
        """Search unit-normalized embeddings matching model_name/version via cosine similarity."""
        q_norm = l2_normalize_vector(query_vector)
        dimensions = int(q_norm.shape[0])

        doc_ids, id_to_row, normed_matrix = self._get_or_load_matrix(
            session,
            model_name=model_name,
            model_version=model_version,
            dimensions=dimensions,
        )
        if normed_matrix is None or not doc_ids:
            return []

        with self._lock:
            ann_idx = self._cached_ann

        # For small filtered candidate sets, exact dot product avoids missing valid IVF hits.
        use_ann = ann_idx is not None and (
            candidate_doc_ids is None or len(candidate_doc_ids) >= self.ann_threshold // 2
        )
        if use_ann and ann_idx is not None:
            ann_hits = ann_idx.search(
                q_norm,
                top_k=top_k,
                candidate_doc_ids=candidate_doc_ids,
                min_similarity=min_similarity,
            )
            return [
                VectorMatch(document_id=m.document_id, similarity=m.similarity) for m in ann_hits
            ]

        if candidate_doc_ids is not None:
            if not candidate_doc_ids:
                return []
            row_indices = [id_to_row[d] for d in candidate_doc_ids if d in id_to_row]
            if not row_indices:
                return []
            sub_ids = [doc_ids[idx] for idx in row_indices]
            sub_matrix = normed_matrix[row_indices]
            scores = sub_matrix @ q_norm
            target_ids = sub_ids
        else:
            scores = normed_matrix @ q_norm
            target_ids = doc_ids

        ranked_indices = np.argsort(-scores)
        matches: list[VectorMatch] = []
        for idx in ranked_indices[:top_k]:
            sim = float(scores[int(idx)])
            if sim >= min_similarity:
                matches.append(
                    VectorMatch(document_id=target_ids[int(idx)], similarity=round(sim, 6))
                )
        return matches
