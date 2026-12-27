"""Directed link-graph construction and damped iterative PageRank authority scoring."""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.crawler.url_normalizer import normalize_url
from app.database.models import Document, PageLink


@dataclass(frozen=True, slots=True)
class PageRankReport:
    """Summary metrics from a link-graph rebuild and PageRank computation."""

    documents: int
    edges: int
    iterations: int
    converged: bool
    max_raw_score: float


def compute_pagerank_scores(
    doc_ids: list[int],
    edges: list[tuple[int, int]],
    *,
    damping: float = 0.85,
    max_iterations: int = 100,
    tolerance: float = 1e-6,
) -> tuple[dict[int, float], int, bool, float]:
    """Compute normalized [0, 1] damped PageRank scores via power iteration.

    Dangling nodes (zero out-degree) redistribute probability mass uniformly
    across all N nodes so total probability mass remains 1.0 at every step.
    """
    n = len(doc_ids)
    if n == 0:
        return {}, 0, True, 0.0
    if n == 1:
        return {doc_ids[0]: 1.0}, 1, True, 1.0

    id_to_idx = {doc_id: idx for idx, doc_id in enumerate(doc_ids)}
    out_neighbors: list[list[int]] = [[] for _ in range(n)]
    seen_edges: set[tuple[int, int]] = set()
    for src_id, dst_id in edges:
        if src_id == dst_id:
            continue
        src_i = id_to_idx.get(src_id)
        dst_i = id_to_idx.get(dst_id)
        if src_i is None or dst_i is None:
            continue
        pair = (src_i, dst_i)
        if pair not in seen_edges:
            seen_edges.add(pair)
            out_neighbors[src_i].append(dst_i)

    out_degree = np.array([len(nbrs) for nbrs in out_neighbors], dtype=np.float64)
    dangling_mask = out_degree == 0
    ranks = np.full(n, 1.0 / n, dtype=np.float64)
    base = (1.0 - damping) / n
    converged = False
    iters = 0

    for step in range(1, max_iterations + 1):
        iters = step
        dangling_mass = float(np.sum(ranks[dangling_mask]))
        next_ranks = np.full(n, base + damping * (dangling_mass / n), dtype=np.float64)
        for src_i, nbrs in enumerate(out_neighbors):
            if nbrs:
                share = damping * (ranks[src_i] / out_degree[src_i])
                for dst_i in nbrs:
                    next_ranks[dst_i] += share
        delta = float(np.sum(np.abs(next_ranks - ranks)))
        ranks = next_ranks
        if delta < tolerance:
            converged = True
            break

    max_raw = float(np.max(ranks)) if n > 0 else 0.0
    if max_raw > 0.0:
        normalized = {doc_ids[i]: round(float(ranks[i] / max_raw), 6) for i in range(n)}
    else:
        normalized = {doc_id: 0.0 for doc_id in doc_ids}
    return normalized, iters, converged, round(max_raw, 8)


def rebuild_link_graph_and_pagerank(
    session: Session,
    *,
    damping: float = 0.85,
    max_iterations: int = 100,
    tolerance: float = 1e-6,
) -> PageRankReport:
    """Rebuild page_links from stored outgoing_links_json and update Document.pagerank_score."""
    rows = list(
        session.execute(
            select(
                Document.id,
                Document.normalized_url,
                Document.outgoing_links_json,
                Document.outgoing_link_anchors_json,
            )
            .where(Document.is_duplicate_of_id.is_(None))
            .order_by(Document.id.asc())
        )
    )
    all_url_rows = list(
        session.execute(select(Document.id, Document.normalized_url, Document.is_duplicate_of_id))
    )
    url_to_id: dict[str, int] = {
        str(norm_url): int(dup_target) if dup_target is not None else int(doc_id)
        for doc_id, norm_url, dup_target in all_url_rows
    }
    doc_ids = [int(r[0]) for r in rows]
    for r in rows:
        url_to_id[str(r[1])] = int(r[0])

    edges: list[tuple[int, int]] = []
    edge_anchors: dict[tuple[int, int], str] = {}
    seen_pairs: set[tuple[int, int]] = set()
    for doc_id_raw, base_url, links_json, anchors_json in rows:
        src_id = int(doc_id_raw)
        try:
            raw_links = json.loads(links_json or "[]")
        except (TypeError, json.JSONDecodeError):
            raw_links = []
        try:
            raw_anchors = json.loads(anchors_json or "{}")
        except (TypeError, json.JSONDecodeError):
            raw_anchors = {}
        if not isinstance(raw_anchors, dict):
            raw_anchors = {}
        if not isinstance(raw_links, list):
            continue
        for raw_link in raw_links:
            if not isinstance(raw_link, str) or not raw_link.strip():
                continue
            try:
                norm_target = normalize_url(raw_link, base_url=str(base_url))
            except ValueError:
                continue
            dst_id = url_to_id.get(norm_target)
            if dst_id is None or dst_id == src_id:
                continue
            pair = (src_id, dst_id)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                edges.append(pair)
                anchor_val = raw_anchors.get(norm_target) or raw_anchors.get(raw_link) or ""
                if isinstance(anchor_val, str) and anchor_val.strip():
                    edge_anchors[pair] = anchor_val.strip()[:160]

    session.execute(delete(PageLink))
    if edges:
        session.add_all(
            [
                PageLink(
                    source_doc_id=src,
                    target_doc_id=dst,
                    anchor_text=edge_anchors.get((src, dst), ""),
                )
                for src, dst in edges
            ]
        )

    scores, iterations, converged, max_raw = compute_pagerank_scores(
        doc_ids,
        edges,
        damping=damping,
        max_iterations=max_iterations,
        tolerance=tolerance,
    )

    session.execute(update(Document).values(pagerank_score=0.0))
    if scores:
        batch_rows = [{"id": doc_id, "pagerank_score": score} for doc_id, score in scores.items()]
        session.execute(update(Document), batch_rows)
        session.expire_all()
    session.flush()

    return PageRankReport(
        documents=len(doc_ids),
        edges=len(edges),
        iterations=iterations,
        converged=converged,
        max_raw_score=max_raw,
    )
