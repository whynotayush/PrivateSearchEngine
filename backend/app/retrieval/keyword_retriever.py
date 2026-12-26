"""Keyword retrieval using custom positional inverted index and exact BM25 scoring."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, defer

from app.database.models import Collection, ContentSource, Document, Domain, PageLink
from app.indexing.inverted_index import CustomInvertedIndex, PostingRecord
from app.indexing.tokenizer import TextAnalyzer
from app.ranking.bm25 import BM25Scorer, TermScoreDetail
from app.ranking.explanations import RankingExplanation
from app.ranking.freshness import compute_freshness_score
from app.ranking.ranking_engine import RankingEngine
from app.retrieval.query_parser import (
    AndExpr,
    ImplicitGroup,
    ParsedQuery,
    QueryAtom,
    QueryExpr,
)

_SAFE_SEARCH_STRICT_BLOCKLIST = frozenset({"adult", "porn", "xxx", "nsfw", "casino", "gambling"})
_SAFE_SEARCH_MODERATE_BLOCKLIST = frozenset({"porn", "xxx", "nsfw"})
_QUERY_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SearchFilters:
    """Validated search constraints."""

    domain: str | None = None
    language: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    safe_search: str = "moderate"
    vertical: str | None = None  # all | web | news | documents | bookmarks | docs
    collection_id: int | None = None
    source_id: int | None = None
    file_type: str | None = None
    owner_id: str | None = None
    enforce_tenant: bool = False


@dataclass(frozen=True, slots=True)
class RetrievedCandidate:
    """Candidate document returned by a retriever prior to pagination."""

    document: Document
    domain_host: str
    score: float
    explanation: RankingExplanation


def passes_safe_search(doc: Document, domain_host: str, mode: str) -> bool:
    """Apply configurable Safe Search filtering when mode is moderate or strict."""
    if mode == "off":
        return True
    blocked = _SAFE_SEARCH_STRICT_BLOCKLIST if mode == "strict" else _SAFE_SEARCH_MODERATE_BLOCKLIST
    haystack = f"{domain_host} {doc.url} {doc.title}".lower()
    tokens = set(_QUERY_WORD_RE.findall(haystack))
    return tokens.isdisjoint(blocked)


def _has_phrase_with_offsets(
    positions_by_term: dict[str, set[int]],
    phrase_offsets: tuple[tuple[str, int], ...],
) -> bool:
    if not phrase_offsets:
        return False
    first_term, _ = phrase_offsets[0]
    first_positions = positions_by_term.get(first_term)
    if not first_positions:
        return False
    if len(phrase_offsets) == 1:
        return True
    for start_pos in first_positions:
        if all(
            (start_pos + offset) in positions_by_term.get(term, set())
            for term, offset in phrase_offsets
        ):
            return True
    return False


def _positioned_list_to_map(pairs: list[tuple[str, int]]) -> dict[str, set[int]]:
    pos_map: dict[str, set[int]] = defaultdict(set)
    for term, pos in pairs:
        pos_map[term].add(pos)
    return pos_map


def _matches_phrase_any_field(
    positions_by_term: dict[str, set[int]],
    title_pos_map: dict[str, set[int]],
    headings_pos_map: dict[str, set[int]],
    phrase_offsets: tuple[tuple[str, int], ...],
) -> bool:
    return (
        _has_phrase_with_offsets(positions_by_term, phrase_offsets)
        or _has_phrase_with_offsets(title_pos_map, phrase_offsets)
        or _has_phrase_with_offsets(headings_pos_map, phrase_offsets)
    )


def _prefix_match_terms(
    term_keys: Iterable[str],
    prefix: str,
    analyzer: TextAnalyzer,
) -> list[str]:
    keys = list(term_keys)
    direct = [t for t in keys if t.startswith(prefix)]
    if direct or not analyzer.enable_stemming:
        return sorted(direct)
    stemmed = analyzer.normalize_term(prefix, apply_stemming=True)
    if not stemmed or stemmed == prefix:
        return []
    return sorted(t for t in keys if t.startswith(stemmed))


def _eval_query_expr(
    node: QueryExpr,
    term_map: dict[str, PostingRecord],
    positions_by_term: dict[str, set[int]],
    title_pos_map: dict[str, set[int]],
    headings_pos_map: dict[str, set[int]],
    analyzer: TextAnalyzer,
) -> tuple[bool, bool]:
    """Evaluate boolean AST for one document; returns (matched, matched_exact_phrase)."""
    if isinstance(node, QueryAtom):
        if node.kind == "term":
            return node.value in term_map, False
        if node.kind == "prefix":
            return bool(_prefix_match_terms(term_map, node.value, analyzer)), False
        ok = _matches_phrase_any_field(
            positions_by_term, title_pos_map, headings_pos_map, node.phrase_offsets
        )
        return ok, ok

    if isinstance(node, ImplicitGroup):
        if node.required_atoms:
            phrase_hit = False
            for atom in node.required_atoms:
                ok, p_hit = _eval_query_expr(
                    atom, term_map, positions_by_term, title_pos_map, headings_pos_map, analyzer
                )
                if not ok:
                    return False, False
                phrase_hit = phrase_hit or p_hit
            return True, phrase_hit
        matched_any = False
        phrase_hit = False
        for atom in node.optional_atoms:
            ok, p_hit = _eval_query_expr(
                atom, term_map, positions_by_term, title_pos_map, headings_pos_map, analyzer
            )
            if ok:
                matched_any = True
                phrase_hit = phrase_hit or p_hit
        return matched_any, phrase_hit

    if isinstance(node, AndExpr):
        phrase_hit = False
        for child in node.children:
            ok, p_hit = _eval_query_expr(
                child, term_map, positions_by_term, title_pos_map, headings_pos_map, analyzer
            )
            if not ok:
                return False, False
            phrase_hit = phrase_hit or p_hit
        return True, phrase_hit

    matched_any = False
    phrase_hit = False
    for child in node.children:
        ok, p_hit = _eval_query_expr(
            child, term_map, positions_by_term, title_pos_map, headings_pos_map, analyzer
        )
        if ok:
            matched_any = True
            phrase_hit = phrase_hit or p_hit
    return matched_any, phrase_hit


def _domain_labels_match_query(domain_host: str, raw_query: str) -> bool:
    """Boost only when query words match non-TLD domain labels (avoids matching 'com'/'org')."""
    if not domain_host:
        return False
    raw_labels = [lbl for lbl in domain_host.lower().split(".") if lbl]
    if not raw_labels:
        return False
    significant_labels = set(raw_labels[:-1]) if len(raw_labels) > 1 else set(raw_labels)
    query_words = {w.lower() for w in _QUERY_WORD_RE.findall(raw_query) if len(w) >= 3}
    return any(w in significant_labels for w in query_words)


def matches_domain_exclusion(domain_host: str, excluded_domains: tuple[str, ...]) -> bool:
    """Return True when domain_host matches or is a subdomain of an excluded domain."""
    if not excluded_domains or not domain_host:
        return False
    low = domain_host.lower()
    return any(low == ex or low.endswith(f".{ex}") for ex in excluded_domains)


def matches_field_operators(
    doc: Document,
    domain_host: str,
    parsed_query: ParsedQuery,
    analyzer: TextAnalyzer,
    *,
    collection_names: dict[int, str] | None = None,
    source_names: dict[int, str] | None = None,
    body_positions: dict[str, set[int]] | None = None,
) -> bool:
    """Enforce -site:, intitle:, -intitle:, inurl:, -inurl:, metadata, and NEAR/n operators."""
    if matches_domain_exclusion(domain_host, parsed_query.excluded_domains):
        return False
    low_url = (doc.url or "").lower()
    if parsed_query.url_terms and not all(tok in low_url for tok in parsed_query.url_terms):
        return False
    if parsed_query.excluded_url_terms and any(
        tok in low_url for tok in parsed_query.excluded_url_terms
    ):
        return False
    if parsed_query.title_terms or parsed_query.excluded_title_terms:
        title_toks = set(analyzer.tokenize(doc.title or "", language=doc.language)) | set(
            analyzer.tokenize(doc.title or "", preserve_stopwords=True, language=doc.language)
        )
        if parsed_query.title_terms and not all(
            tok in title_toks for tok in parsed_query.title_terms
        ):
            return False
        if parsed_query.excluded_title_terms and any(
            tok in title_toks for tok in parsed_query.excluded_title_terms
        ):
            return False
    if parsed_query.file_types:
        ft = (doc.file_type or "").lower()
        if ft not in parsed_query.file_types:
            return False
    if parsed_query.author_query and parsed_query.author_query not in (doc.author or "").lower():
        return False
    if parsed_query.doc_type and (doc.doc_type or "web").lower() != parsed_query.doc_type:
        return False
    if parsed_query.collection_name:
        cid = doc.collection_id
        cname = (collection_names or {}).get(cid or -1, "").lower()
        if parsed_query.collection_name.lower() not in cname:
            return False
    if parsed_query.source_name:
        sid = doc.source_id
        sname = (source_names or {}).get(sid or -1, "").lower()
        if parsed_query.source_name.lower() not in sname:
            return False
    if parsed_query.before_date:
        cutoff_b = date.fromisoformat(parsed_query.before_date)
        doc_dt = doc.published_at or doc.crawled_at
        if doc_dt.date() > cutoff_b:
            return False
    if parsed_query.after_date:
        cutoff_a = date.fromisoformat(parsed_query.after_date)
        doc_dt = doc.published_at or doc.crawled_at
        if doc_dt.date() < cutoff_a:
            return False
    if parsed_query.near_clauses and body_positions is not None:
        for t1, t2, max_dist in parsed_query.near_clauses:
            p1 = body_positions.get(t1)
            p2 = body_positions.get(t2)
            if not p1 or not p2:
                return False
            if not any(abs(a - b) <= max_dist for a in p1 for b in p2):
                return False
    return True


def apply_domain_diversity(
    candidates: list[RetrievedCandidate],
    *,
    max_per_domain: int,
) -> tuple[list[RetrievedCandidate], int]:
    """Limit results per domain while preserving rank order; returns (kept, collapsed_count)."""
    if max_per_domain <= 0 or len(candidates) <= 1:
        return candidates, 0
    counts: dict[str, int] = defaultdict(int)
    kept: list[RetrievedCandidate] = []
    collapsed = 0
    for cand in candidates:
        key = (cand.domain_host or "").lower()
        if counts[key] >= max_per_domain:
            collapsed += 1
            continue
        counts[key] += 1
        kept.append(cand)
    return kept, collapsed


def load_filtered_documents(
    session: Session,
    *,
    doc_ids: set[int] | None,
    filters: SearchFilters,
    include_main_text: bool = False,
) -> dict[int, tuple[Document, str]]:
    """Fetch non-duplicate documents matching SQL filter predicates (deferring main_text)."""
    stmt = (
        select(Document, Domain.host)
        .join(Domain, Document.domain_id == Domain.id)
        .where(Document.is_duplicate_of_id.is_(None))
    )
    if not include_main_text:
        stmt = stmt.options(defer(Document.main_text))
    if doc_ids is not None:
        if not doc_ids:
            return {}
        stmt = stmt.where(Document.id.in_(doc_ids))
    if filters.domain:
        domain_val = filters.domain.lower()
        stmt = stmt.where((Domain.host == domain_val) | (Domain.host.endswith(f".{domain_val}")))
    if filters.language:
        stmt = stmt.where(Document.language == filters.language.lower())
    if filters.date_from is not None:
        start_dt = datetime.combine(filters.date_from, time.min, tzinfo=UTC)
        stmt = stmt.where(
            (Document.published_at >= start_dt)
            | ((Document.published_at.is_(None)) & (Document.crawled_at >= start_dt))
        )
    if filters.date_to is not None:
        end_dt = datetime.combine(filters.date_to, time.max, tzinfo=UTC)
        stmt = stmt.where(
            (Document.published_at <= end_dt)
            | ((Document.published_at.is_(None)) & (Document.crawled_at <= end_dt))
        )
    if filters.vertical and filters.vertical != "all":
        vertical_map = {
            "web": "web",
            "news": "news",
            "documents": "document",
            "document": "document",
            "bookmarks": "bookmark",
            "bookmark": "bookmark",
            "docs": "docs",
        }
        mapped = vertical_map.get(filters.vertical.lower())
        if mapped:
            stmt = stmt.where(Document.doc_type == mapped)
    if filters.collection_id is not None:
        stmt = stmt.where(Document.collection_id == filters.collection_id)
    if filters.source_id is not None:
        stmt = stmt.where(Document.source_id == filters.source_id)
    if filters.file_type:
        stmt = stmt.where(Document.file_type == filters.file_type.lower().lstrip("."))
    if filters.enforce_tenant and filters.owner_id:
        stmt = stmt.where(or_(Document.owner_id.is_(None), Document.owner_id == filters.owner_id))

    matched: dict[int, tuple[Document, str]] = {}
    for doc, host in session.execute(stmt):
        if passes_safe_search(doc, host, filters.safe_search):
            matched[doc.id] = (doc, host)
    return matched


class KeywordRetriever:
    """Boolean AST, phrase, prefix, and BM25 retriever backed by CustomInvertedIndex."""

    def __init__(
        self,
        *,
        inverted_index: CustomInvertedIndex,
        analyzer: TextAnalyzer,
        ranking_engine: RankingEngine,
    ) -> None:
        self.inverted_index = inverted_index
        self.analyzer = analyzer
        self.ranking_engine = ranking_engine
        self.bm25 = BM25Scorer(
            k1=ranking_engine.weights.bm25_k1,
            b=ranking_engine.weights.bm25_b,
        )

    def retrieve(
        self,
        session: Session,
        parsed_query: ParsedQuery,
        filters: SearchFilters,
    ) -> list[RetrievedCandidate]:
        """Retrieve and score matching documents using exact inverted index postings."""
        if parsed_query.is_empty:
            return []

        operator_only = (
            parsed_query.expr is None
            and not parsed_query.all_positive_terms
            and not parsed_query.exact_phrases
            and not parsed_query.prefix_terms
            and not parsed_query.or_groups
            and bool(
                parsed_query.title_terms
                or parsed_query.url_terms
                or parsed_query.file_types
                or parsed_query.author_query
                or parsed_query.collection_name
                or parsed_query.source_name
                or parsed_query.doc_type
                or parsed_query.before_date
                or parsed_query.after_date
            )
        )
        col_names: dict[int, str] | None = None
        src_names: dict[int, str] | None = None
        if parsed_query.collection_name:
            col_names = {
                int(cid): str(cname)
                for cid, cname in session.execute(select(Collection.id, Collection.name))
            }
        if parsed_query.source_name:
            src_names = {
                int(sid): str(sname)
                for sid, sname in session.execute(select(ContentSource.id, ContentSource.name))
            }
        if operator_only:
            stats = self.inverted_index.get_corpus_stats(session)
            if stats.total_documents == 0:
                return []
            all_docs = load_filtered_documents(
                session, doc_ids=None, filters=filters, include_main_text=False
            )
            excluded_op_ids: set[int] = set()
            if parsed_query.must_not_terms:
                neg_postings = self.inverted_index.lookup_postings(
                    session,
                    exact_terms=set(parsed_query.must_not_terms),
                    prefix_terms=set(),
                    include_positions=False,
                )
                for neg_term in parsed_query.must_not_terms:
                    for rec in neg_postings.get(neg_term, []):
                        excluded_op_ids.add(rec.document_id)
            now_utc = datetime.now(UTC)
            op_results: list[RetrievedCandidate] = []
            for doc, domain_host in all_docs.values():
                if doc.id in excluded_op_ids:
                    continue
                if not matches_field_operators(
                    doc,
                    domain_host,
                    parsed_query,
                    self.analyzer,
                    collection_names=col_names,
                    source_names=src_names,
                ):
                    continue
                freshness = compute_freshness_score(doc.published_at, doc.crawled_at, now=now_utc)
                score, explanation = self.ranking_engine.score_keyword_candidate(
                    term_details=(),
                    title_match_ratio=1.0 if parsed_query.title_terms else 0.0,
                    headings_match_ratio=0.0,
                    exact_phrase_match=False,
                    freshness_score=freshness,
                    domain_matched=False,
                    query_coverage_ratio=1.0,
                    pagerank_score=float(doc.pagerank_score or 0.0),
                    anchor_match_ratio=0.0,
                )
                op_results.append(
                    RetrievedCandidate(
                        document=doc,
                        domain_host=domain_host,
                        score=score,
                        explanation=explanation,
                    )
                )
            op_results.sort(key=lambda item: (-item.score, item.document.id))
            return op_results

        exact_lookup_terms = (
            set(parsed_query.all_positive_terms)
            | set(parsed_query.must_not_terms)
            | {t for phrase in parsed_query.excluded_phrases for t in phrase}
        )
        need_positions = bool(
            parsed_query.exact_phrase_offsets
            or parsed_query.excluded_phrase_offsets
            or parsed_query.exact_phrases
            or parsed_query.excluded_phrases
            or parsed_query.near_clauses
        )
        postings_by_term = self.inverted_index.lookup_postings(
            session,
            exact_terms=exact_lookup_terms,
            prefix_terms=set(parsed_query.prefix_terms),
            include_positions=need_positions,
        )
        if not postings_by_term:
            return []

        stats = self.inverted_index.get_corpus_stats(session)
        if stats.total_documents == 0:
            return []
        field_avgs = session.execute(
            select(
                func.coalesce(func.avg(Document.title_token_count), 0.0),
                func.coalesce(func.avg(Document.headings_token_count), 0.0),
            ).where(Document.is_duplicate_of_id.is_(None))
        ).one()
        avg_title_len = float(field_avgs[0] or 0.0)
        avg_headings_len = float(field_avgs[1] or 0.0)

        # Map doc_id -> {term -> PostingRecord}
        doc_postings: dict[int, dict[str, PostingRecord]] = defaultdict(dict)
        for term, records in postings_by_term.items():
            for rec in records:
                doc_postings[rec.document_id][term] = rec

        excluded_doc_ids: set[int] = set()
        for neg_term in parsed_query.must_not_terms:
            for rec in postings_by_term.get(neg_term, []):
                excluded_doc_ids.add(rec.document_id)

        positive_doc_ids: set[int] = set()
        for term in parsed_query.all_positive_terms:
            for rec in postings_by_term.get(term, []):
                positive_doc_ids.add(rec.document_id)
        for prefix in parsed_query.prefix_terms:
            for term in _prefix_match_terms(postings_by_term, prefix, self.analyzer):
                for rec in postings_by_term.get(term, []):
                    positive_doc_ids.add(rec.document_id)

        candidate_ids = positive_doc_ids - excluded_doc_ids
        if not candidate_ids:
            return []

        docs_by_id = load_filtered_documents(
            session, doc_ids=candidate_ids, filters=filters, include_main_text=False
        )
        if not docs_by_id:
            return []

        exact_offsets = parsed_query.exact_phrase_offsets or tuple(
            tuple((t, i) for i, t in enumerate(p)) for p in parsed_query.exact_phrases
        )
        excluded_offsets = parsed_query.excluded_phrase_offsets or tuple(
            tuple((t, i) for i, t in enumerate(p)) for p in parsed_query.excluded_phrases
        )

        now_utc = datetime.now(UTC)
        incoming_anchors_by_doc: dict[int, list[str]] = defaultdict(list)
        if docs_by_id:
            for target_id, anchor_txt in session.execute(
                select(PageLink.target_doc_id, PageLink.anchor_text).where(
                    PageLink.target_doc_id.in_(list(docs_by_id.keys())),
                    PageLink.anchor_text != "",
                )
            ):
                incoming_anchors_by_doc[int(target_id)].append(str(anchor_txt))
        results: list[RetrievedCandidate] = []

        for doc_id, (doc, domain_host) in docs_by_id.items():
            term_map = doc_postings.get(doc_id, {})

            positions_by_term = (
                {t: set(rec.positions) for t, rec in term_map.items()} if need_positions else {}
            )
            if not matches_field_operators(
                doc,
                domain_host,
                parsed_query,
                self.analyzer,
                collection_names=col_names,
                source_names=src_names,
                body_positions=positions_by_term if need_positions else None,
            ):
                continue
            title_pos_map = (
                _positioned_list_to_map(self.analyzer.tokenize_with_raw_positions(doc.title))
                if need_positions
                else {}
            )
            headings_pos_map = (
                _positioned_list_to_map(
                    self.analyzer.tokenize_with_raw_positions(doc.headings_text)
                )
                if need_positions
                else {}
            )

            if any(
                _matches_phrase_any_field(positions_by_term, title_pos_map, headings_pos_map, ex_p)
                for ex_p in excluded_offsets
            ):
                continue

            matched_any_phrase = False
            if parsed_query.expr is not None:
                expr_ok, matched_any_phrase = _eval_query_expr(
                    parsed_query.expr,
                    term_map,
                    positions_by_term,
                    title_pos_map,
                    headings_pos_map,
                    self.analyzer,
                )
                if not expr_ok:
                    continue
            else:
                if any(req not in term_map for req in parsed_query.must_terms):
                    continue
                if any(not any(opt in term_map for opt in grp) for grp in parsed_query.or_groups):
                    continue
                if parsed_query.prefix_terms and any(
                    not _prefix_match_terms(term_map, prefix, self.analyzer)
                    for prefix in parsed_query.prefix_terms
                ):
                    continue
                if exact_offsets:
                    if not all(
                        _matches_phrase_any_field(
                            positions_by_term, title_pos_map, headings_pos_map, p
                        )
                        for p in exact_offsets
                    ):
                        continue
                    matched_any_phrase = True

            # Score all positive query terms + matched prefix expansions via BM25
            scoring_terms = list(parsed_query.all_positive_terms)
            for prefix in parsed_query.prefix_terms:
                for matched_term in _prefix_match_terms(term_map, prefix, self.analyzer):
                    if matched_term not in scoring_terms:
                        scoring_terms.append(matched_term)

            term_details: list[TermScoreDetail] = []
            matched_base_units = 0
            title_hits = 0
            headings_hits = 0

            for term in scoring_terms:
                posting = term_map.get(term)
                if posting is None:
                    continue
                detail = self.bm25.score_term_bm25f(
                    term=term,
                    tf=posting.term_frequency,
                    df=posting.document_frequency,
                    doc_length=max(1, doc.token_count),
                    avg_doc_length=stats.avg_doc_length,
                    total_documents=stats.total_documents,
                    title_tf=posting.title_frequency,
                    headings_tf=posting.headings_frequency,
                    title_length=doc.title_token_count,
                    avg_title_length=avg_title_len,
                    headings_length=doc.headings_token_count,
                    avg_headings_length=avg_headings_len,
                )
                term_details.append(detail)

            # Avoid denominator dilution from many matching prefix expansions:
            # each exact term counts once, and each prefix counts once.
            for term in parsed_query.all_positive_terms:
                posting = term_map.get(term)
                if posting is not None:
                    matched_base_units += 1
                    if posting.title_frequency > 0:
                        title_hits += 1
                    if posting.headings_frequency > 0:
                        headings_hits += 1
            for prefix in parsed_query.prefix_terms:
                matched_keys = _prefix_match_terms(term_map, prefix, self.analyzer)
                prefix_postings = [term_map[k] for k in matched_keys]
                if prefix_postings:
                    matched_base_units += 1
                    if any(rec.title_frequency > 0 for rec in prefix_postings):
                        title_hits += 1
                    if any(rec.headings_frequency > 0 for rec in prefix_postings):
                        headings_hits += 1

            denom = max(1, len(parsed_query.all_positive_terms) + len(parsed_query.prefix_terms))
            title_ratio = min(1.0, title_hits / denom)
            headings_ratio = min(1.0, headings_hits / denom)
            coverage_ratio = min(1.0, matched_base_units / denom)
            anchor_ratio = 0.0
            anchor_texts = incoming_anchors_by_doc.get(doc_id)
            if anchor_texts:
                anchor_terms = set(self.analyzer.tokenize(" ".join(anchor_texts)))
                anchor_hits = sum(1 for t in parsed_query.all_positive_terms if t in anchor_terms)
                anchor_hits += sum(
                    1
                    for p in parsed_query.prefix_terms
                    if _prefix_match_terms(anchor_terms, p, self.analyzer)
                )
                anchor_ratio = min(1.0, anchor_hits / denom)
            freshness = compute_freshness_score(doc.published_at, doc.crawled_at, now=now_utc)
            domain_matched = _domain_labels_match_query(
                domain_host,
                " ".join((*parsed_query.all_positive_terms, *parsed_query.prefix_terms)),
            )

            score, explanation = self.ranking_engine.score_keyword_candidate(
                term_details=tuple(term_details),
                title_match_ratio=title_ratio,
                headings_match_ratio=headings_ratio,
                exact_phrase_match=matched_any_phrase,
                freshness_score=freshness,
                domain_matched=domain_matched,
                query_coverage_ratio=coverage_ratio,
                pagerank_score=float(doc.pagerank_score or 0.0),
                anchor_match_ratio=anchor_ratio,
            )

            results.append(
                RetrievedCandidate(
                    document=doc,
                    domain_host=domain_host,
                    score=score,
                    explanation=explanation,
                )
            )

        results.sort(key=lambda item: (-item.score, item.document.id))
        return results
