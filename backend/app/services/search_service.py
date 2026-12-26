"""Search execution, pagination, sorting, suggestions, and history service."""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from datetime import UTC, date, datetime

from sqlalchemy import select

from app.database.models import Document
from app.database.repositories import HistoryRepository, SettingsRepository
from app.parser.html_parser import parse_html_document
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.retrieval.bangs import parse_local_bangs
from app.retrieval.instant_answers import compute_instant_answer
from app.retrieval.keyword_retriever import (
    RetrievedCandidate,
    SearchFilters,
    apply_domain_diversity,
)
from app.retrieval.query_expansion import extract_related_terms
from app.retrieval.query_parser import parse_search_query
from app.retrieval.snippets import build_highlighted_segments, build_highlighted_snippet
from app.retrieval.spellcheck import suggest_did_you_mean
from app.schemas.api import (
    FacetBucketSchema,
    InstantAnswerSchema,
    RankingExplanationSchema,
    SearchFacetsSchema,
    SearchResponseSchema,
    SearchResultItemSchema,
    SnippetSegmentSchema,
    SuggestItemSchema,
    SuggestResponseSchema,
    TermExplanationSchema,
)
from app.security.validation import (
    sanitize_text_input,
    validate_date_range,
    validate_domain_filter,
    validate_language_filter,
)
from app.services.container import AppContainer


def _sort_timestamp(candidate: RetrievedCandidate) -> datetime:
    dt = candidate.document.published_at or candidate.document.crawled_at
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class SearchService:
    """Orchestrates query parsing, hybrid retrieval, sorting, snippet generation, and history."""

    def __init__(self, container: AppContainer) -> None:
        self.container = container

    def search(
        self,
        *,
        q: str,
        mode: str | None = None,
        vertical: str = "all",
        collection_id: int | None = None,
        source_id: int | None = None,
        file_type: str | None = None,
        page: int = 1,
        page_size: int | None = None,
        domain: str | None = None,
        language: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort: str | None = None,
        safe_search: str | None = None,
        max_per_domain: int = 0,
        explain: bool = True,
        private_mode: bool = False,
        owner_id: str = "default",
        enforce_tenant: bool = False,
    ) -> SearchResponseSchema:
        """Execute a search request and return paginated, ranked results with safe snippets."""
        started = time.perf_counter()
        validate_date_range(date_from, date_to)

        bangs = parse_local_bangs(q)
        effective_q = bangs.cleaned_query or q
        mode = mode or bangs.mode
        resolved_sort = sort if sort is not None else (bangs.sort or "relevance")
        safe_search = safe_search or bangs.safe_search
        language = language or bangs.language
        effective_vertical = (vertical or "all").lower().strip()

        parsed = parse_search_query(effective_q, self.container.analyzer)
        effective_domain = validate_domain_filter(domain) or parsed.inline_domain
        effective_lang = validate_language_filter(language) or parsed.inline_language
        inline_ft = parsed.file_types[0] if parsed.file_types else ""
        effective_file_type = (file_type or inline_ft).lower().lstrip(".") or None

        with self.container.db.session() as session:
            app_settings = SettingsRepository(session).get_or_create(self.container.settings)
            requested_mode = (mode or app_settings.default_search_mode).lower()
            resolved_page_size = min(
                page_size or app_settings.default_page_size, app_settings.max_page_size
            )
            resolved_safe_search = safe_search or app_settings.safe_search_mode

            ranking_sig = (
                f"{app_settings.bm25_k1}:{app_settings.bm25_b}:{app_settings.rrf_k}:"
                f"{app_settings.keyword_weight}:{app_settings.semantic_weight}:"
                f"{app_settings.freshness_weight}:{app_settings.pagerank_weight}:"
                f"{app_settings.anchor_weight}:{app_settings.reranker_mode}:{app_settings.reranker_top_k}"
            )
            cache_key = ""
            if not private_mode:
                cache_key = self.container.query_cache.build_key(
                    corpus_revision=self.container.corpus_revision,
                    owner_id=owner_id if enforce_tenant else "__public__",
                    query=parsed.raw_query,
                    mode=requested_mode,
                    vertical=effective_vertical,
                    filters={
                        "d": effective_domain,
                        "l": effective_lang,
                        "df": date_from.isoformat() if date_from else None,
                        "dt": date_to.isoformat() if date_to else None,
                        "s": resolved_sort,
                        "ss": resolved_safe_search,
                        "cid": collection_id,
                        "sid": source_id,
                        "ft": effective_file_type,
                    },
                    ranking_signature=ranking_sig,
                    model_version=app_settings.embedding_model_name
                    if app_settings.embeddings_enabled
                    else "none",
                    page=page,
                    page_size=resolved_page_size,
                    max_per_domain=max_per_domain,
                    explain=explain,
                )
                cached_resp = self.container.query_cache.get(cache_key)
                if isinstance(cached_resp, SearchResponseSchema):
                    duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
                    self.container.metrics.record_search(cached_resp.effective_mode, duration_ms)
                    return cached_resp.model_copy(
                        update={"cached": True, "duration_ms": duration_ms}
                    )

            filters = SearchFilters(
                domain=effective_domain,
                language=effective_lang,
                date_from=date_from,
                date_to=date_to,
                safe_search=resolved_safe_search,
                vertical=effective_vertical,
                collection_id=collection_id,
                source_id=source_id,
                file_type=effective_file_type,
                owner_id=owner_id,
                enforce_tenant=enforce_tenant,
            )

            retriever = self.container.build_retriever(app_settings)
            candidates, effective_mode = retriever.retrieve(
                session,
                parsed_query=parsed,
                filters=filters,
                mode=requested_mode,
            )

            reranker = self.container.build_reranker(app_settings.reranker_mode)
            if reranker is not None and resolved_sort == "relevance" and len(candidates) > 1:
                candidates = reranker.rerank(
                    session,
                    query_text=parsed.raw_query,
                    ordered_query_terms=list(parsed.all_positive_terms),
                    candidates=candidates,
                    top_k=app_settings.reranker_top_k,
                )

            if resolved_sort == "date":
                candidates.sort(
                    key=lambda c: (_sort_timestamp(c), c.score),
                    reverse=True,
                )

            domain_counts = Counter(c.domain_host for c in candidates if c.domain_host)
            lang_counts = Counter(c.document.language for c in candidates if c.document.language)
            facets = SearchFacetsSchema(
                domains=[
                    FacetBucketSchema(value=dom, count=cnt)
                    for dom, cnt in sorted(domain_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
                ],
                languages=[
                    FacetBucketSchema(value=lang, count=cnt)
                    for lang, cnt in sorted(lang_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
                ],
            )
            candidates, collapsed_count = apply_domain_diversity(
                candidates, max_per_domain=max_per_domain
            )
            total_results = len(candidates)
            did_you_mean = (
                suggest_did_you_mean(session, parsed.raw_query)
                if total_results == 0 and parsed.raw_query
                else None
            )
            related_queries = (
                extract_related_terms(
                    docs_text=[
                        f"{c.document.title} {c.document.headings_text}".strip()
                        for c in candidates[:12]
                    ],
                    query_terms=set(parsed.all_positive_terms),
                    analyzer=self.container.analyzer,
                    limit=5,
                )
                if total_results > 0 and page == 1
                else []
            )
            total_pages = (
                max(1, math.ceil(total_results / resolved_page_size)) if total_results else 0
            )
            start_idx = (page - 1) * resolved_page_size
            page_slice = candidates[start_idx : start_idx + resolved_page_size]

            # Fetch deferred main_text only for the paginated slice returned to the client
            slice_ids = [cand.document.id for cand in page_slice]
            main_texts: dict[int, str] = {}
            if slice_ids:
                for doc_id_val, text_val in session.execute(
                    select(Document.id, Document.main_text).where(Document.id.in_(slice_ids))
                ):
                    main_texts[int(doc_id_val)] = str(text_val or "")

            highlight_terms = set(parsed.all_positive_terms)
            results: list[SearchResultItemSchema] = []
            for cand in page_slice:
                doc = cand.document
                title_segs = build_highlighted_segments(
                    doc.title or doc.url,
                    highlight_terms=highlight_terms,
                    prefix_terms=parsed.prefix_terms,
                    analyzer=self.container.analyzer,
                )
                snippet_segs = build_highlighted_snippet(
                    main_texts.get(doc.id, ""),
                    doc.meta_description,
                    highlight_terms=highlight_terms,
                    prefix_terms=parsed.prefix_terms,
                    analyzer=self.container.analyzer,
                )
                exp = cand.explanation
                exp_schema = (
                    RankingExplanationSchema(
                        mode=exp.mode,
                        final_score=exp.final_score,
                        bm25_score=exp.bm25_score,
                        bm25_k1=exp.bm25_k1,
                        bm25_b=exp.bm25_b,
                        term_breakdown=[
                            TermExplanationSchema(
                                term=t.term,
                                term_frequency=t.term_frequency,
                                title_frequency=t.title_frequency,
                                headings_frequency=t.headings_frequency,
                                document_frequency=t.document_frequency,
                                idf=t.idf,
                                bm25_component=t.bm25_component,
                            )
                            for t in exp.term_breakdown
                        ],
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
                        proximity_score=exp.proximity_score,
                        rerank_score=exp.rerank_score,
                        domain_boost=exp.domain_boost,
                        query_coverage_ratio=exp.query_coverage_ratio,
                        signals_summary=list(exp.signals_summary),
                    )
                    if explain
                    else None
                )
                results.append(
                    SearchResultItemSchema(
                        document_id=doc.id,
                        url=doc.url,
                        normalized_url=doc.normalized_url,
                        canonical_url=doc.canonical_url,
                        domain=cand.domain_host,
                        title=doc.title or doc.url,
                        title_segments=[
                            SnippetSegmentSchema(text=s.text, highlighted=s.highlighted)
                            for s in title_segs
                        ],
                        snippet_segments=[
                            SnippetSegmentSchema(text=s.text, highlighted=s.highlighted)
                            for s in snippet_segs
                        ],
                        meta_description=doc.meta_description,
                        language=doc.language,
                        author=doc.author,
                        publisher=doc.publisher,
                        doc_type=doc.doc_type or "web",
                        file_type=doc.file_type,
                        programming_lang=doc.programming_lang,
                        source_id=doc.source_id,
                        collection_id=doc.collection_id,
                        published_at=doc.published_at,
                        crawled_at=doc.crawled_at,
                        word_count=doc.word_count,
                        score=cand.score,
                        explanation=exp_schema,
                    )
                )

            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            self.container.metrics.record_search(effective_mode, duration_ms)
            raw_instant = compute_instant_answer(parsed.raw_query) if page == 1 else None
            instant_answer = (
                InstantAnswerSchema(
                    kind=raw_instant.kind,
                    expression=raw_instant.expression,
                    value=raw_instant.value,
                    detail=raw_instant.detail,
                )
                if raw_instant is not None
                else None
            )

            should_store_history = (not private_mode) and bool(app_settings.store_search_history)
            if parsed.raw_query and should_store_history:
                HistoryRepository(session).record_search(
                    query_text=parsed.raw_query,
                    normalized_query=parsed.normalized_query or parsed.raw_query.lower(),
                    mode=effective_mode,
                    result_count=total_results,
                    duration_ms=duration_ms,
                    filters={
                        "domain": effective_domain,
                        "language": effective_lang,
                        "date_from": date_from.isoformat() if date_from else None,
                        "date_to": date_to.isoformat() if date_to else None,
                        "sort": resolved_sort,
                        "safe_search": resolved_safe_search,
                        "vertical": effective_vertical,
                    },
                    store_history=should_store_history,
                    owner_id=owner_id,
                    retention_days=app_settings.history_retention_days,
                )

        response = SearchResponseSchema(
            query=parsed.raw_query,
            normalized_query=parsed.normalized_query,
            requested_mode=requested_mode,
            effective_mode=effective_mode,
            vertical=effective_vertical,
            private_mode=private_mode,
            cached=False,
            total_results=total_results,
            collapsed_count=collapsed_count,
            page=page,
            page_size=resolved_page_size,
            total_pages=total_pages,
            duration_ms=duration_ms,
            did_you_mean=did_you_mean,
            instant_answer=instant_answer,
            related_queries=related_queries,
            facets=facets,
            results=results,
        )
        if not private_mode and cache_key:
            self.container.query_cache.set(cache_key, response)
        return response

    def suggest(
        self,
        *,
        q: str,
        limit: int = 8,
        owner_id: str = "default",
        private_mode: bool = False,
    ) -> SuggestResponseSchema:
        """Suggest completions from local query history and indexed vocabulary terms."""
        cleaned = sanitize_text_input(q, max_length=128)
        if not cleaned:
            return SuggestResponseSchema(query="", suggestions=[])

        suggestions: list[SuggestItemSchema] = []
        seen: set[str] = set()
        with self.container.db.session() as session:
            app_settings = SettingsRepository(session).get_or_create(self.container.settings)
            if not private_mode and app_settings.store_search_history:
                for item in HistoryRepository(session).suggest_from_history(
                    cleaned,
                    limit=limit,
                    owner_id=owner_id,
                    retention_days=app_settings.history_retention_days,
                ):
                    key = item.lower()
                    if key not in seen:
                        seen.add(key)
                        suggestions.append(SuggestItemSchema(text=item, source="history"))

            remaining = max(0, limit - len(suggestions))
            if remaining > 0:
                last_word = cleaned.split()[-1]
                prefix_base = " ".join(cleaned.split()[:-1])
                surface_terms = self.container.ft_backend.suggest_surface_terms(
                    session, last_word, limit=remaining * 2
                )
                vocab_terms = (
                    surface_terms
                    if len(surface_terms) >= remaining
                    else list(
                        dict.fromkeys(
                            [
                                *surface_terms,
                                *self.container.inverted_index.suggest_terms(
                                    session, last_word, limit=remaining * 2
                                ),
                            ]
                        )
                    )
                )
                for term in vocab_terms:
                    candidate = f"{prefix_base} {term}".strip() if prefix_base else term
                    key = candidate.lower()
                    if key not in seen:
                        seen.add(key)
                        suggestions.append(SuggestItemSchema(text=candidate, source="vocabulary"))
                        if len(suggestions) >= limit:
                            break

        return SuggestResponseSchema(query=cleaned, suggestions=suggestions[:limit])


class CrawlService:
    """Orchestrates crawl job creation, synchronous/background execution, and document ingestion."""

    def __init__(self, container: AppContainer) -> None:
        self.container = container

    async def execute_job(self, job_id: int) -> None:
        """Run a crawl job end-to-end: fetch -> parse -> deduplicate -> index -> optional embed."""
        import json

        from app.crawler.js_renderer import IsolatedJsRendererClient
        from app.crawler.policies import CrawlPolicy
        from app.crawler.scheduler import CrawlerEngine
        from app.database.repositories import CrawlJobRepository

        with self.container.db.session() as session:
            job = CrawlJobRepository(session).get_job(job_id)
            if job is None:
                raise ValueError(f"CrawlJob {job_id} not found")
            allowed_domains = frozenset(json.loads(job.allowed_domains_json))
            blocked_domains = frozenset(json.loads(job.blocked_domains_json))
            max_depth = job.max_depth
            max_pages = job.max_pages
            collection_id = job.collection_id

        policy = CrawlPolicy(
            max_depth=max_depth,
            max_pages=max_pages,
            allowed_domains=allowed_domains,
            blocked_domains=blocked_domains,
            default_delay_seconds=self.container.settings.crawler_default_delay_seconds,
            respect_robots=self.container.settings.crawler_respect_robots,
            allow_loopback_in_tests=self.container.settings.crawler_allow_loopback_in_tests,
            max_concurrency=self.container.settings.crawler_max_concurrency,
            max_per_domain_concurrency=self.container.settings.crawler_max_per_domain_concurrency,
            timeout_seconds=self.container.settings.crawler_timeout_seconds,
            max_redirects=self.container.settings.crawler_max_redirects,
            max_response_bytes=self.container.settings.crawler_max_response_bytes,
            max_retries=self.container.settings.crawler_max_retries,
        )

        js_renderer = (
            IsolatedJsRendererClient(
                self.container.settings.js_renderer_url,
                timeout_seconds=self.container.settings.crawler_timeout_seconds,
                max_response_bytes=self.container.settings.crawler_max_response_bytes,
                allow_loopback_in_tests=self.container.settings.crawler_allow_loopback_in_tests,
                auth_token=self.container.settings.js_renderer_token,
                resolver=self.container.crawler_resolver,
            )
            if self.container.settings.js_renderer_url.strip()
            else None
        )

        engine = CrawlerEngine(
            db=self.container.db,
            user_agent=self.container.settings.crawler_user_agent,
            policy=policy,
            resolver=self.container.crawler_resolver,
            transport=self.container.crawler_transport,
            js_renderer=js_renderer,
        )

        def _ingest_sync(fetch_result: object, domain_id: int) -> list[str]:
            from app.crawler.fetcher import FetchResult

            assert isinstance(fetch_result, FetchResult)
            parsed = parse_html_document(fetch_result.html, base_url=fetch_result.final_url)
            with self.container.ingest_lock, self.container.db.session() as session:
                doc = self.container.document_indexer.index_parsed_page(
                    session,
                    parsed,
                    http_status=fetch_result.status_code,
                    domain_id=domain_id,
                    etag=fetch_result.etag,
                    last_modified=fetch_result.last_modified,
                    collection_id=collection_id,
                )
                emb_status = self.container.model_manager.status()
                if emb_status.enabled and emb_status.available:
                    updated_emb = self.container.embedding_generator.ensure_document_embedding(
                        session, doc
                    )
                    if updated_emb:
                        self.container.vector_store.invalidate_cache()
            self.container.bump_corpus_revision()
            return list(parsed.links)

        async def _on_page_fetched(fetch_result: object, domain_id: int) -> list[str]:
            return await asyncio.to_thread(_ingest_sync, fetch_result, domain_id)

        await engine.run_job(job_id, _on_page_fetched)

        with self.container.db.session() as session:
            done_job = CrawlJobRepository(session).get_job(job_id)
            should_pagerank = bool(
                done_job is not None
                and done_job.pages_indexed > 0
                and done_job.status in {"completed", "completed_with_errors"}
            )
        if should_pagerank:

            def _refresh_pagerank_sync() -> None:
                with self.container.ingest_lock, self.container.db.session() as session:
                    rebuild_link_graph_and_pagerank(session)
                self.container.bump_corpus_revision()

            await asyncio.to_thread(_refresh_pagerank_sync)
