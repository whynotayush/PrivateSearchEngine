"""Post-retrieval near-duplicate (SimHash) and topic (TF-IDF cosine) result clustering."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

import numpy as np

from app.indexing.language_profiles import LANGUAGE_STOPWORDS, normalize_lang_code
from app.parser.deduplication import is_near_duplicate
from app.retrieval.keyword_retriever import RetrievedCandidate

_TERM_RE = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class CandidateCluster:
    """Primary candidate plus collapsed syndicated/near-duplicate or topically close siblings."""

    cluster_id: str
    topic_label: str
    primary: RetrievedCandidate
    members: tuple[RetrievedCandidate, ...]


def _extract_terms(candidate: RetrievedCandidate) -> list[str]:
    lang = normalize_lang_code(candidate.document.language)
    sw = LANGUAGE_STOPWORDS.get(lang, LANGUAGE_STOPWORDS["en"])
    text = (
        f"{candidate.document.title} {candidate.document.headings_text}"
        f" {candidate.document.meta_description}"
    )
    unigrams = [t.lower() for t in _TERM_RE.findall(text) if len(t) >= 2 and t.lower() not in sw]
    # Add title-only unigrams extra weight and bigrams to capture shared series/article headlines
    title_toks = [
        t.lower()
        for t in _TERM_RE.findall(candidate.document.title or "")
        if len(t) >= 2 and t.lower() not in sw
    ]
    bigrams = [f"{title_toks[i]}_{title_toks[i + 1]}" for i in range(len(title_toks) - 1)]
    return [*unigrams, *title_toks, *bigrams]


def _url_shares_series_prefix(url_a: str, url_b: str) -> bool:
    """Return True when two URLs share host and stem path prefix (e.g. /tuning-1 vs /tuning-2)."""
    norm_a = re.sub(
        r"[-_/]?(?:\d+|one|two|three|four|five|part-\w+)$", "", url_a.lower().rstrip("/")
    )
    norm_b = re.sub(
        r"[-_/]?(?:\d+|one|two|three|four|five|part-\w+)$", "", url_b.lower().rstrip("/")
    )
    return bool(norm_a and norm_a == norm_b and "/" in norm_a)


def _build_tfidf_matrix(term_lists: list[list[str]]) -> tuple[np.ndarray, list[str]]:
    n_docs = len(term_lists)
    if n_docs == 0:
        return np.zeros((0, 0), dtype=np.float32), []
    df: Counter[str] = Counter()
    tfs: list[Counter[str]] = []
    for terms in term_lists:
        c = Counter(terms)
        tfs.append(c)
        for term in c:
            df[term] += 1
    vocab = sorted(df.keys())
    if not vocab:
        return np.zeros((n_docs, 0), dtype=np.float32), []
    idx = {term: i for i, term in enumerate(vocab)}
    mat = np.zeros((n_docs, len(vocab)), dtype=np.float32)
    for row, c in enumerate(tfs):
        for term, freq in c.items():
            idf = math.log((n_docs + 1.0) / (df[term] + 1.0)) + 1.0
            mat[row, idx[term]] = (1.0 + math.log(freq)) * idf
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    return mat / norms, vocab


def _topic_label(indices: list[int], mat: np.ndarray, vocab: list[str]) -> str:
    if mat.shape[1] == 0 or not indices:
        return "Related results"
    centroid = mat[indices].mean(axis=0)
    top_idx = np.argsort(-centroid)[:3]
    words = [vocab[int(i)] for i in top_idx if centroid[int(i)] > 0.0]
    return " · ".join(words) if words else "Related results"


def cluster_candidates(
    candidates: list[RetrievedCandidate],
    *,
    simhash_distance: int = 8,
    cosine_threshold: float = 0.45,
    max_cluster_size: int = 6,
) -> tuple[list[RetrievedCandidate], list[CandidateCluster], int]:
    """Group syndicated or near-duplicate stories under the highest-ranked primary result.

    Returns ``(primary_results, clusters, collapsed_count)`` preserving original relevance order.
    """
    if len(candidates) <= 1:
        return candidates, [], 0

    term_lists = [_extract_terms(c) for c in candidates]
    tfidf, vocab = _build_tfidf_matrix(term_lists)

    assigned = [False] * len(candidates)
    primaries: list[RetrievedCandidate] = []
    clusters: list[CandidateCluster] = []
    collapsed_count = 0

    for i, cand_i in enumerate(candidates):
        if assigned[i]:
            continue
        assigned[i] = True
        members_idx: list[int] = []
        primaries.append(cand_i)

        for j in range(i + 1, len(candidates)):
            if assigned[j] or len(members_idx) >= max_cluster_size - 1:
                continue
            cand_j = candidates[j]
            near_dup = is_near_duplicate(
                cand_i.document.simhash,
                cand_j.document.simhash,
                max_distance=simhash_distance,
            )
            cos_sim = float(np.dot(tfidf[i], tfidf[j])) if tfidf.shape[1] > 0 else 0.0
            same_series = (
                _url_shares_series_prefix(
                    cand_i.document.normalized_url, cand_j.document.normalized_url
                )
                and cand_i.domain_host == cand_j.domain_host
            )
            if near_dup or same_series or cos_sim >= cosine_threshold:
                assigned[j] = True
                members_idx.append(j)

        if members_idx:
            collapsed_count += len(members_idx)
            cluster_id = f"cl-{cand_i.document.id}"
            all_idx = [i, *members_idx]
            label = _topic_label(all_idx, tfidf, vocab)
            clusters.append(
                CandidateCluster(
                    cluster_id=cluster_id,
                    topic_label=label,
                    primary=cand_i,
                    members=tuple(candidates[j] for j in members_idx),
                )
            )

    return primaries, clusters, collapsed_count


def evaluate_clustering_purity_and_pair_f1(
    predicted_clusters: list[set[int]],
    gold_clusters: list[set[int]],
) -> dict[str, float]:
    """Compute purity and pairwise F1 against labeled duplicate/topic clusters."""
    total = sum(len(c) for c in predicted_clusters)
    if total == 0 or not gold_clusters:
        return {"purity": 0.0, "pair_f1": 0.0}

    doc_to_gold: dict[int, int] = {}
    for gid, gcluster in enumerate(gold_clusters):
        for doc_id in gcluster:
            doc_to_gold[doc_id] = gid

    correct = 0
    for pcluster in predicted_clusters:
        counts = Counter(doc_to_gold[d] for d in pcluster if d in doc_to_gold)
        if counts:
            correct += counts.most_common(1)[0][1]
    purity = correct / total

    def _pairs(clusters: list[set[int]]) -> set[tuple[int, int]]:
        out: set[tuple[int, int]] = set()
        for cl in clusters:
            ordered = sorted(cl)
            for a_i in range(len(ordered)):
                for b_i in range(a_i + 1, len(ordered)):
                    out.add((ordered[a_i], ordered[b_i]))
        return out

    pred_pairs = _pairs(predicted_clusters)
    gold_pairs = _pairs(gold_clusters)
    if not pred_pairs and not gold_pairs:
        return {"purity": round(purity, 4), "pair_f1": 1.0}
    tp = len(pred_pairs & gold_pairs)
    if tp == 0:
        return {"purity": round(purity, 4), "pair_f1": 0.0}
    prec = tp / len(pred_pairs)
    rec = tp / len(gold_pairs)
    f1 = (2 * prec * rec) / (prec + rec)
    return {"purity": round(purity, 4), "pair_f1": round(f1, 4)}
