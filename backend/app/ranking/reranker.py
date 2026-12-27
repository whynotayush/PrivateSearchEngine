"""Second-stage reranking: minimum-span term proximity and optional ONNX cross-encoder."""

from __future__ import annotations

import heapq
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from sqlalchemy.orm import Session

from app.indexing.inverted_index import CustomInvertedIndex
from app.ranking.explanations import RankingExplanation
from app.retrieval.keyword_retriever import RetrievedCandidate

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RerankScore:
    """Computed second-stage rerank telemetry for one candidate."""

    document_id: int
    proximity_score: float
    rerank_score: float


def compute_min_span_proximity(
    positions_by_term: dict[str, list[int]],
    ordered_query_terms: list[str],
) -> float:
    """Compute [0, 1] proximity score from the minimum covering window of query terms.

    Uses a k-way min-heap over sorted term position lists: O(T log Q).
    Adds an in-order bonus (+0.25, capped at 1.0) when the tightest span preserves query order.
    """
    unique_terms: list[str] = []
    seen: set[str] = set()
    for term in ordered_query_terms:
        if term not in seen and positions_by_term.get(term):
            seen.add(term)
            unique_terms.append(term)

    k = len(unique_terms)
    if k < 2:
        return 0.0

    sorted_lists = [sorted(positions_by_term[t]) for t in unique_terms]
    heap: list[tuple[int, int, int]] = []
    current_max = -1
    for list_idx, pos_list in enumerate(sorted_lists):
        first_pos = pos_list[0]
        heapq.heappush(heap, (first_pos, list_idx, 0))
        if first_pos > current_max:
            current_max = first_pos

    best_span = 10**9
    best_ordered = False

    while len(heap) == k:
        min_pos, list_idx, elem_idx = heapq.heappop(heap)
        span = current_max - min_pos + 1
        if span <= best_span:
            window_positions = [0] * k
            window_positions[list_idx] = min_pos
            for p_val, l_idx, _ in heap:
                window_positions[l_idx] = p_val
            is_ordered = all(window_positions[i] < window_positions[i + 1] for i in range(k - 1))
            if span < best_span or (is_ordered and not best_ordered):
                best_span = span
                best_ordered = is_ordered

        next_idx = elem_idx + 1
        if next_idx >= len(sorted_lists[list_idx]):
            break
        next_pos = sorted_lists[list_idx][next_idx]
        heapq.heappush(heap, (next_pos, list_idx, next_idx))
        if next_pos > current_max:
            current_max = next_pos

    if best_span >= 10**9:
        return 0.0

    tightness = 1.0 / (1.0 + max(0, best_span - k) / float(k))
    # Reserve 0.2 headroom so adjacent in-order matches strictly outrank adjacent reversed matches.
    score = (0.8 * tightness) + (0.2 if best_ordered else 0.0)
    return round(min(1.0, score), 4)


class RerankerBackend(Protocol):
    """Protocol for pluggable second-stage rerankers."""

    name: str

    def rerank(
        self,
        session: Session,
        *,
        query_text: str,
        ordered_query_terms: list[str],
        candidates: list[RetrievedCandidate],
        top_k: int,
    ) -> list[RetrievedCandidate]: ...


def _attach_rerank_explanation(
    cand: RetrievedCandidate,
    *,
    proximity_score: float,
    rerank_score: float | None,
    new_score: float,
    label: str,
) -> RetrievedCandidate:
    exp = cand.explanation
    extra_notes = list(exp.signals_summary)
    if proximity_score > 0.0:
        extra_notes.append(f"Term proximity score {proximity_score:.3f}")
    if rerank_score is not None:
        extra_notes.append(f"{label} rerank score {rerank_score:.3f}")
    updated_exp = RankingExplanation(
        mode=exp.mode,
        final_score=round(new_score, 8 if exp.mode == "hybrid" else 6),
        bm25_score=exp.bm25_score,
        bm25_k1=exp.bm25_k1,
        bm25_b=exp.bm25_b,
        term_breakdown=exp.term_breakdown,
        semantic_similarity=exp.semantic_similarity,
        rrf_keyword_rank=exp.rrf_keyword_rank,
        rrf_semantic_rank=exp.rrf_semantic_rank,
        rrf_score=exp.rrf_score,
        title_match_ratio=exp.title_match_ratio,
        headings_match_ratio=exp.headings_match_ratio,
        anchor_match_ratio=exp.anchor_match_ratio,
        exact_phrase_match=exp.exact_phrase_match,
        freshness_score=exp.freshness_score,
        pagerank_score=exp.pagerank_score,
        proximity_score=proximity_score,
        rerank_score=rerank_score,
        domain_boost=exp.domain_boost,
        query_coverage_ratio=exp.query_coverage_ratio,
        signals_summary=tuple(extra_notes),
    )
    return RetrievedCandidate(
        document=cand.document,
        domain_host=cand.domain_host,
        score=updated_exp.final_score,
        explanation=updated_exp,
    )


class ProximityReranker:
    """Pure-Python second-stage reranker boosting tight, ordered query-term spans."""

    name = "proximity"

    def __init__(self, inverted_index: CustomInvertedIndex, *, boost_weight: float = 0.75) -> None:
        self.inverted_index = inverted_index
        self.boost_weight = boost_weight

    def rerank(
        self,
        session: Session,
        *,
        query_text: str,  # noqa: ARG002
        ordered_query_terms: list[str],
        candidates: list[RetrievedCandidate],
        top_k: int,
    ) -> list[RetrievedCandidate]:
        if len(candidates) <= 1 or len(set(ordered_query_terms)) < 2 or top_k <= 1:
            return candidates

        head = candidates[:top_k]
        tail = candidates[top_k:]
        head_ids = {c.document.id for c in head}

        postings_by_term = self.inverted_index.lookup_postings(
            session,
            exact_terms=set(ordered_query_terms),
            prefix_terms=set(),
            include_positions=True,
        )
        doc_term_positions: dict[int, dict[str, list[int]]] = {doc_id: {} for doc_id in head_ids}
        for term, records in postings_by_term.items():
            for rec in records:
                if rec.document_id in head_ids and rec.positions:
                    doc_term_positions[rec.document_id][term] = list(rec.positions)

        reranked: list[RetrievedCandidate] = []
        for cand in head:
            prox = compute_min_span_proximity(
                doc_term_positions.get(cand.document.id, {}),
                ordered_query_terms,
            )
            # Keep boost commensurate with BM25 (~0.5-10), cosine (~0-1), or RRF (~0.01-0.02) scale
            if cand.explanation.mode == "hybrid":
                scale = 0.008
            elif cand.explanation.mode == "semantic":
                scale = 0.08
            else:
                scale = self.boost_weight
            boost = prox * scale
            new_score = cand.score + boost
            reranked.append(
                _attach_rerank_explanation(
                    cand,
                    proximity_score=prox,
                    rerank_score=round(prox, 4),
                    new_score=new_score,
                    label="Proximity",
                )
            )
        reranked.sort(key=lambda item: (-item.score, item.document.id))
        return [*reranked, *tail]


class OnnxCrossEncoderReranker:
    """Optional local ONNX sequence-classification cross-encoder (no PyTorch required)."""

    name = "onnx_cross_encoder"

    def __init__(self, model_dir: Path, *, max_length: int = 256) -> None:
        import threading

        self.model_dir = model_dir
        self.max_length = max_length
        self._session: Any = None
        self._tokenizer: Any = None
        self._input_names: set[str] = set()
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> bool:
        if self._session is not None and self._tokenizer is not None:
            return True
        with self._lock:
            if self._session is not None and self._tokenizer is not None:
                return True
            onnx_path = self.model_dir / "model.onnx"
            vocab_path = self.model_dir / "vocab.txt"
            if not onnx_path.is_file() or not vocab_path.is_file():
                return False
            try:
                import onnxruntime

                from app.embeddings.onnx_provider import WordPieceTokenizer

                ort_mod: Any = onnxruntime
                self._tokenizer = WordPieceTokenizer.from_vocab_file(vocab_path)
                self._session = ort_mod.InferenceSession(
                    str(onnx_path), providers=["CPUExecutionProvider"]
                )
                self._input_names = {inp.name for inp in self._session.get_inputs()}
                return True
            except Exception as exc:
                logger.warning("ONNX cross-encoder unavailable: %s", exc)
                self._session = None
                self._tokenizer = None
                return False

    def rerank(
        self,
        session: Session,  # noqa: ARG002
        *,
        query_text: str,
        ordered_query_terms: list[str],  # noqa: ARG002
        candidates: list[RetrievedCandidate],
        top_k: int,
    ) -> list[RetrievedCandidate]:
        if len(candidates) <= 1 or top_k <= 1 or not self._ensure_loaded():
            return candidates

        head = candidates[:top_k]
        tail = candidates[top_k:]
        # Keep reranked head strictly above tail floor so cross-encoder never inverts pagination.
        tail_floor = (tail[0].score + 1e-4) if tail else 0.0
        scored: list[RetrievedCandidate] = []
        for cand in head:
            body_excerpt = (getattr(cand.document, "main_text", "") or "")[:400]
            passage = (
                f"{cand.document.title} {cand.document.meta_description} {body_excerpt}".strip()
            )
            input_ids, attention_mask, token_type_ids = self._tokenizer.encode_pair(
                query_text, passage, max_length=self.max_length
            )
            feeds: dict[str, Any] = {
                "input_ids": np.asarray(input_ids, dtype=np.int64),
                "attention_mask": np.asarray(attention_mask, dtype=np.int64),
            }
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = np.asarray(token_type_ids, dtype=np.int64)
            logits = np.asarray(self._session.run(None, feeds)[0], dtype=np.float32).reshape(-1)
            # For 2-logit binary classifiers [neg, pos], take pos - neg margin.
            raw_score = float(logits[1] - logits[0]) if logits.size == 2 else float(logits[0])
            prob = float(1.0 / (1.0 + np.exp(-max(-20.0, min(20.0, raw_score)))))
            new_score = tail_floor + prob
            scored.append(
                _attach_rerank_explanation(
                    cand,
                    proximity_score=cand.explanation.proximity_score,
                    rerank_score=round(prob, 4),
                    new_score=new_score,
                    label="Cross-encoder",
                )
            )
        scored.sort(key=lambda item: (-item.score, item.document.id))
        return [*scored, *tail]
