"""Hybrid search orchestrator combining keyword and optional semantic retrieval."""

from __future__ import annotations

import re
from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.database.models import Collection, ContentSource
from app.embeddings.model_manager import ModelManager
from app.ranking.ranking_engine import RankingEngine
from app.retrieval.keyword_retriever import (
    KeywordRetriever,
    RetrievedCandidate,
    SearchFilters,
    _matches_phrase_any_field,
    _positioned_list_to_map,
    matches_field_operators,
)
from app.retrieval.query_parser import ParsedQuery
from app.retrieval.result_merger import merge_with_rrf
from app.retrieval.semantic_retriever import SemanticRetriever

_FILTER_TOKEN_RE = re.compile(
    r'(?:^|\s)-?(?:site|domain|lang|intitle|title|inurl|intext|author|collection|source|type|filetype|before|after|prog|symbol):(?:"[^"]*"|[^\s)]+)',
    re.IGNORECASE,
)
_EXACT_PREFIX_RE = re.compile(r"\bexact:", re.IGNORECASE)
_NEG_PHRASE_RE = re.compile(r'(?:^|\s)-"[^"]*"')
_NEG_TERM_RE = re.compile(r"(?:^|\s|\()-([^\s)]+)")
_BOOL_OP_RE = re.compile(r"\b(?:AND|OR|NOT|NEAR/\d{1,2})\b")


def _build_semantic_query(parsed_query: ParsedQuery) -> str:
    """Strip boolean operators, exclusions, and inline filters (keeping exact: terms)."""
    cleaned = _FILTER_TOKEN_RE.sub(" ", parsed_query.raw_query)
    cleaned = _EXACT_PREFIX_RE.sub(" ", cleaned)
    cleaned = _NEG_PHRASE_RE.sub(" ", cleaned)
    cleaned = _NEG_TERM_RE.sub(" ", cleaned)
    cleaned = _BOOL_OP_RE.sub(" ", cleaned)
    cleaned = cleaned.replace('"', " ").replace("(", " ").replace(")", " ").replace("*", " ")
    cleaned = " ".join(cleaned.split())
    return cleaned


class HybridRetriever:
    """Dispatches keyword, semantic, or RRF hybrid retrieval based on mode and availability."""

    def __init__(
        self,
        *,
        keyword_retriever: KeywordRetriever,
        semantic_retriever: SemanticRetriever,
        model_manager: ModelManager,
        ranking_engine: RankingEngine,
    ) -> None:
        self.keyword_retriever = keyword_retriever
        self.semantic_retriever = semantic_retriever
        self.model_manager = model_manager
        self.ranking_engine = ranking_engine

    def _filter_semantic_candidates(
        self,
        session: Session,
        candidates: list[RetrievedCandidate],
        parsed_query: ParsedQuery,
        kw_hits: list[RetrievedCandidate] | None,
        filters: SearchFilters,
    ) -> list[RetrievedCandidate]:
        """Enforce negative terms, excluded phrases, and strict boolean/phrase clauses."""
        if not candidates:
            return []

        strict_boolean = (
            parsed_query.has_explicit_and
            or parsed_query.has_explicit_or
            or bool(parsed_query.must_terms)
            or bool(parsed_query.exact_phrases)
            or bool(parsed_query.exact_phrase_offsets)
            or bool(parsed_query.prefix_terms)
            or bool(parsed_query.near_clauses)
        )
        if strict_boolean and kw_hits is not None:
            allowed_ids = {c.document.id for c in kw_hits}
            candidates = [c for c in candidates if c.document.id in allowed_ids]
            if not candidates:
                return []

        has_exclusions = bool(
            parsed_query.must_not_terms
            or parsed_query.excluded_phrases
            or parsed_query.excluded_phrase_offsets
            or parsed_query.excluded_domains
            or parsed_query.title_terms
            or parsed_query.excluded_title_terms
            or parsed_query.url_terms
            or parsed_query.excluded_url_terms
            or parsed_query.file_types
            or parsed_query.author_query
            or parsed_query.doc_type
            or parsed_query.collection_name
            or parsed_query.source_name
            or parsed_query.programming_lang
            or parsed_query.symbols
            or parsed_query.before_date
            or parsed_query.after_date
        )
        if not has_exclusions:
            return candidates

        col_names: dict[int, str] | None = None
        src_names: dict[int, str] | None = None
        if parsed_query.collection_name:
            c_stmt = select(Collection.id, Collection.name)
            if filters.enforce_tenant and filters.owner_id:
                c_stmt = c_stmt.where(
                    or_(Collection.owner_id == filters.owner_id, Collection.is_public.is_(True))
                )
            col_names = {int(cid): str(cname) for cid, cname in session.execute(c_stmt)}
        if parsed_query.source_name:
            s_stmt = select(ContentSource.id, ContentSource.name)
            if filters.enforce_tenant and filters.owner_id:
                s_stmt = s_stmt.where(ContentSource.owner_id == filters.owner_id)
            src_names = {int(sid): str(sname) for sid, sname in session.execute(s_stmt)}

        excluded_offsets = parsed_query.excluded_phrase_offsets or tuple(
            tuple((t, i) for i, t in enumerate(p)) for p in parsed_query.excluded_phrases
        )
        lookup_terms = set(parsed_query.must_not_terms) | {
            t for phrase in parsed_query.excluded_phrases for t in phrase
        }
        postings_by_term = self.keyword_retriever.inverted_index.lookup_postings(
            session,
            exact_terms=lookup_terms,
            prefix_terms=set(),
            include_positions=bool(excluded_offsets),
        )
        excluded_ids: set[int] = set()
        for neg_term in parsed_query.must_not_terms:
            for rec in postings_by_term.get(neg_term, []):
                excluded_ids.add(rec.document_id)

        positions_by_doc: dict[int, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
        if excluded_offsets:
            for term, recs in postings_by_term.items():
                for rec in recs:
                    positions_by_doc[rec.document_id][term].update(rec.positions)

        filtered: list[RetrievedCandidate] = []
        analyzer = self.keyword_retriever.analyzer
        for cand in candidates:
            doc = cand.document
            if not matches_field_operators(
                doc,
                cand.domain_host,
                parsed_query,
                analyzer,
                collection_names=col_names,
                source_names=src_names,
            ):
                continue
            if doc.id in excluded_ids:
                continue
            if excluded_offsets:
                body_pos = positions_by_doc.get(doc.id, {})
                title_pos = _positioned_list_to_map(
                    analyzer.tokenize_with_raw_positions(doc.title, language=doc.language)
                )
                head_pos = _positioned_list_to_map(
                    analyzer.tokenize_with_raw_positions(doc.headings_text, language=doc.language)
                )
                if any(
                    _matches_phrase_any_field(body_pos, title_pos, head_pos, ex_p)
                    for ex_p in excluded_offsets
                ):
                    continue
            filtered.append(cand)
        return filtered

    def retrieve(
        self,
        session: Session,
        *,
        parsed_query: ParsedQuery,
        filters: SearchFilters,
        mode: str,
    ) -> tuple[list[RetrievedCandidate], str]:
        """Execute search in requested mode; returns (candidates, effective_mode)."""
        normalized_mode = mode.lower().strip()
        emb_status = self.model_manager.status()
        semantic_ready = emb_status.enabled and emb_status.available
        semantic_query = _build_semantic_query(parsed_query)

        if normalized_mode == "keyword":
            return (
                self.keyword_retriever.retrieve(session, parsed_query, filters),
                "keyword",
            )

        if normalized_mode == "semantic":
            if not semantic_ready:
                # Fall back cleanly rather than failing if semantic is requested while disabled
                return (
                    self.keyword_retriever.retrieve(session, parsed_query, filters),
                    "keyword",
                )
            sem_only = self.semantic_retriever.retrieve(session, semantic_query, filters)
            strict_boolean = (
                parsed_query.has_explicit_and
                or parsed_query.has_explicit_or
                or bool(parsed_query.must_terms)
                or bool(parsed_query.exact_phrases)
                or bool(parsed_query.exact_phrase_offsets)
                or bool(parsed_query.prefix_terms)
                or bool(parsed_query.near_clauses)
            )
            kw_constraint = (
                self.keyword_retriever.retrieve(session, parsed_query, filters)
                if strict_boolean
                else None
            )
            return (
                self._filter_semantic_candidates(
                    session, sem_only, parsed_query, kw_constraint, filters
                ),
                "semantic",
            )

        # Hybrid mode
        kw_hits = self.keyword_retriever.retrieve(session, parsed_query, filters)
        if not semantic_ready:
            return kw_hits, "keyword"

        sem_raw = self.semantic_retriever.retrieve(session, semantic_query, filters)
        sem_hits = self._filter_semantic_candidates(
            session, sem_raw, parsed_query, kw_hits, filters
        )
        if not sem_hits:
            return kw_hits, "keyword"

        merged = merge_with_rrf(
            keyword_results=kw_hits,
            semantic_results=sem_hits,
            ranking_engine=self.ranking_engine,
        )
        return merged, "hybrid"
