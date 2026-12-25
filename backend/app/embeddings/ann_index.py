"""Pure-NumPy IVF-Flat Approximate Nearest-Neighbor (ANN) index for unit-normalized vectors."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class AnnMatch:
    """Single approximate nearest-neighbor similarity hit."""

    document_id: int
    similarity: float


class IVFFlatIndex:
    """Deterministic K-Means IVF-Flat index over L2-normalized float32 embeddings.

    Partitions vectors into ``nlist`` Voronoi cells around unit-normalized centroids
    and evaluates exact dot-product cosine similarity inside the ``nprobe`` closest cells.
    """

    def __init__(
        self,
        *,
        centroids: NDArray[np.float32],
        cell_doc_ids: list[list[int]],
        cell_row_indices: list[NDArray[np.int32]],
        matrix: NDArray[np.float32],
        doc_id_to_row: dict[int, int],
    ) -> None:
        self.centroids = centroids
        self.cell_doc_ids = cell_doc_ids
        self.cell_row_indices = cell_row_indices
        self.matrix = matrix
        self.doc_id_to_row = doc_id_to_row

    @property
    def nlist(self) -> int:
        return int(self.centroids.shape[0])

    @classmethod
    def build(
        cls,
        doc_ids: list[int],
        normed_matrix: NDArray[np.float32],
        *,
        nlist: int | None = None,
        max_iters: int = 15,
        seed: int = 42,
    ) -> IVFFlatIndex:
        """Cluster normalized vectors with deterministic spherical K-Means."""
        num_docs, dims = normed_matrix.shape
        if num_docs == 0:
            return cls(
                centroids=np.zeros((0, dims), dtype=np.float32),
                cell_doc_ids=[],
                cell_row_indices=[],
                matrix=normed_matrix,
                doc_id_to_row={},
            )

        target_nlist = nlist if nlist is not None else max(1, round(math.sqrt(num_docs)))
        target_nlist = max(1, min(target_nlist, num_docs))

        rng = np.random.default_rng(seed)
        # Seeded K-Means++ style farthest-distance sampling for stable recall
        chosen: list[int] = [int(rng.integers(0, num_docs))]
        while len(chosen) < target_nlist:
            sims = normed_matrix @ normed_matrix[chosen].T
            max_sim = np.max(sims, axis=1)
            dists = np.maximum(0.0, 1.0 - max_sim)
            dists[chosen] = 0.0
            total = float(np.sum(dists))
            if total <= 1e-12:
                remaining = [i for i in range(num_docs) if i not in chosen]
                chosen.append(remaining[0])
            else:
                probs = dists / total
                next_idx = int(rng.choice(num_docs, p=probs))
                if next_idx in chosen:
                    remaining = [i for i in range(num_docs) if i not in chosen]
                    next_idx = remaining[0]
                chosen.append(next_idx)

        centroids = normed_matrix[chosen].copy()
        assignments = np.zeros(num_docs, dtype=np.int32)

        for _ in range(max_iters):
            sims = normed_matrix @ centroids.T
            new_assignments = np.argmax(sims, axis=1).astype(np.int32)
            if np.array_equal(new_assignments, assignments):
                break
            assignments = new_assignments
            for cid in range(target_nlist):
                members = np.nonzero(assignments == cid)[0]
                if members.size == 0:
                    continue
                mean_vec = np.mean(normed_matrix[members], axis=0)
                norm = float(np.linalg.norm(mean_vec))
                if norm > 1e-12:
                    centroids[cid] = (mean_vec / norm).astype(np.float32)

        # Final assignment against converged centroids
        assignments = np.argmax(normed_matrix @ centroids.T, axis=1).astype(np.int32)
        cell_doc_ids: list[list[int]] = []
        cell_row_indices: list[NDArray[np.int32]] = []
        for cid in range(target_nlist):
            members = np.nonzero(assignments == cid)[0].astype(np.int32)
            cell_row_indices.append(members)
            cell_doc_ids.append([doc_ids[int(r)] for r in members])

        return cls(
            centroids=centroids,
            cell_doc_ids=cell_doc_ids,
            cell_row_indices=cell_row_indices,
            matrix=normed_matrix,
            doc_id_to_row={doc_id: idx for idx, doc_id in enumerate(doc_ids)},
        )

    def search(
        self,
        q_norm: NDArray[np.float32],
        *,
        top_k: int = 50,
        nprobe: int | None = None,
        candidate_doc_ids: set[int] | None = None,
        min_similarity: float = 0.0,
    ) -> list[AnnMatch]:
        """Probe closest Voronoi cells and return exact cosine matches among probed docs."""
        if self.nlist == 0:
            return []
        effective_nprobe = (
            nprobe if nprobe is not None else max(1, min(self.nlist, max(4, self.nlist // 2)))
        )
        effective_nprobe = max(1, min(effective_nprobe, self.nlist))

        centroid_sims = self.centroids @ q_norm
        probed_cells = np.argsort(-centroid_sims)[:effective_nprobe]

        row_list: list[int] = []
        doc_list: list[int] = []
        for cid_raw in probed_cells:
            cid = int(cid_raw)
            rows = self.cell_row_indices[cid]
            docs = self.cell_doc_ids[cid]
            if candidate_doc_ids is None:
                row_list.extend(int(r) for r in rows)
                doc_list.extend(docs)
            else:
                for row_i, doc_id in zip(rows, docs, strict=True):
                    if doc_id in candidate_doc_ids:
                        row_list.append(int(row_i))
                        doc_list.append(doc_id)

        if not row_list:
            return []

        sub_matrix = self.matrix[row_list]
        scores = sub_matrix @ q_norm
        ranked = np.argsort(-scores)
        matches: list[AnnMatch] = []
        for pos in ranked[:top_k]:
            sim = float(scores[int(pos)])
            if sim >= min_similarity:
                matches.append(AnnMatch(document_id=doc_list[int(pos)], similarity=round(sim, 6)))
        return matches
