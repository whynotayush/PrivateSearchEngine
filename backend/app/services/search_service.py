"""Search execution, pagination, sorting, suggestions, and history service."""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from datetime import UTC, date, datetime
from urllib.parse import quote

from sqlalchemy import select

from app.database.models import Collection, ContentSource, Document
from app.database.repositories import HistoryRepository, SettingsRepository
from app.parser.html_parser import parse_html_document
from app.ranking.pagerank import rebuild_link_graph_and_pagerank
from app.retrieval.bangs import parse_local_bangs
from app.retrieval.clustering import CandidateCluster, cluster_candidates
from app.retrieval.instant_answers import compute_instant_answer
from app.retrieval.keyword_retriever import (
    RetrievedCandidate,
    SearchFilters,
    apply_domain_diversity,
)
from app.retrieval.knowledge_cards import select_knowledge_card
from app.retrieval.prf import extract_prf_terms
from app.retrieval.query_expansion import extract_related_terms
from app.retrieval.query_parser import parse_search_query
from app.retrieval.snippets import build_highlighted_segments, build_highlighted_snippet
from app.retrieval.spellcheck import suggest_did_you_mean
from app.schemas.api import (
    CodeSnippetSchema,
    FacetBucketSchema,
    ImageMetadataSchema,
    InstantAnswerSchema,
    KnowledgeEntitySchema,
    KnowledgeFactSchema,
    PrfSuggestionSchema,
    RankingExplanationSchema,
    ResultClusterSchema,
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
        programming_lang: str | None = None,
        symbol: str | None = None,
        page: int = 1,
        page_size: int | None = None,
        domain: str | None = None,
        language: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort: str | None = None,
        safe_search: str | None = None,
        max_per_domain: int = 0,
        cluster_duplicates: bool = True,
        enable_prf: bool = False,
        explain: bool = True,
        private_mode: bool = False,
        owner_id: str = "default",
        enforce_tenant: bool = False,
    ) -> SearchResponseSchema:
        """Execute a search request and return paginated, ranked results with safe snippets."""
        import json

        started = time.perf_counter()
        validate_date_range(date_from, date_to)

        bangs = parse_local_bangs(q)
        effective_q = bangs.cleaned_query or q
        mode = mode or bangs.mode
        resolved_sort = sort if sort is not None else (bangs.sort or "relevance")
        safe_search = safe_search or bangs.safe_search
        language = language or bangs.language
        effective_vertical = (
            (vertical if (vertical and vertical != "all") else (bangs.vertical or "all"))
            .lower()
            .strip()
        )

        parsed = parse_search_query(effective_q, self.container.analyzer)
        effective_domain = validate_domain_filter(domain) or parsed.inline_domain
        effective_lang = validate_language_filter(language) or parsed.inline_language
        inline_ft = parsed.file_types[0] if parsed.file_types else ""
        effective_file_type = (file_type or inline_ft).lower().lstrip(".") or None
        effective_prog_lang = (programming_lang or parsed.programming_lang or "").lower() or None
        raw_sym = symbol or (parsed.symbols[0] if parsed.symbols else "") or ""
        effective_symbol = raw_sym.strip() or None

        with self.container.db.session() as session:
            if enforce_tenant and collection_id is not None:
                col = session.get(Collection, collection_id)
                if col is None or (col.owner_id != owner_id and not col.is_public):
                    raise ValueError("Collection not found or access denied.")
            if enforce_tenant and source_id is not None:
                src = session.get(ContentSource, source_id)
                if src is None or src.owner_id != owner_id:
                    raise ValueError("Source not found or access denied.")
            app_settings = SettingsRepository(session).get_or_create(self.container.settings)
            requested_mode = (mode or app_settings.default_search_mode).lower()
            resolved_page_size = min(
                page_size or app_settings.default_page_size, app_settings.max_page_size
            )
            resolved_safe_search = safe_search or app_settings.safe_search_mode
            use_clustering = bool(cluster_duplicates and app_settings.clustering_enabled)
            use_prf = bool(enable_prf or app_settings.prf_enabled)

            ranking_sig = (
                f"{app_settings.bm25_k1}:{app_settings.bm25_b}:{app_settings.rrf_k}:"
                f"{app_settings.keyword_weight}:{app_settings.semantic_weight}:"
                f"{app_settings.freshness_weight}:{app_settings.pagerank_weight}:"
                f"{app_settings.anchor_weight}:{app_settings.reranker_mode}:{app_settings.reranker_top_k}:"
                f"{int(use_clustering)}:{int(use_prf)}:{int(self.container.settings.enable_stemming)}"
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
                        "pl": effective_prog_lang,
                        "sym": effective_symbol,
                    },
                    ranking_signature=ranking_sig,
                    model_version=(
                        f"{self.container.settings.embedding_provider}:"
                        f"{app_settings.embedding_model_name}:"
                        f"{self.container.settings.embedding_model_version}"
                        if app_settings.embeddings_enabled
                        else "none"
                    ),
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
                programming_lang=effective_prog_lang,
                symbol=effective_symbol,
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
            prog_counts = Counter(
                c.document.programming_lang for c in candidates if c.document.programming_lang
            )
            facets = SearchFacetsSchema(
                domains=[
                    FacetBucketSchema(value=dom, count=cnt)
                    for dom, cnt in sorted(domain_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
                ],
                languages=[
                    FacetBucketSchema(value=lang, count=cnt)
                    for lang, cnt in sorted(lang_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
                ],
                programming_langs=[
                    FacetBucketSchema(value=pl, count=cnt)
                    for pl, cnt in sorted(prog_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
                ],
            )
            candidates, collapsed_count = apply_domain_diversity(
                candidates, max_per_domain=max_per_domain
            )
            raw_clusters: list[CandidateCluster] = []
            clustered_count = 0
            cluster_by_primary_id: dict[int, tuple[str, list[RetrievedCandidate], str]] = {}
            if (
                use_clustering
                and effective_vertical not in {"code", "images"}
                and len(candidates) > 1
            ):
                candidates, raw_clusters, clustered_count = cluster_candidates(candidates)
                for cl in raw_clusters:
                    cluster_by_primary_id[cl.primary.document.id] = (
                        cl.cluster_id,
                        list(cl.members),
                        cl.topic_label,
                    )
            total_results = len(candidates)
            did_you_mean = (
                suggest_did_you_mean(session, parsed.raw_query)
                if total_results <= 3 and parsed.raw_query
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
                    language=effective_lang,
                )
                if total_results > 0 and page == 1
                else []
            )
            prf_items = (
                [
                    PrfSuggestionSchema(term=pt.term, weight=pt.weight, source=pt.source)
                    for pt in extract_prf_terms(parsed.raw_query, candidates)
                ]
                if use_prf and total_results > 0 and page == 1
                else []
            )
            kc_query = " ".join(parsed.all_positive_terms).strip() or parsed.raw_query
            raw_kc = (
                select_knowledge_card(kc_query, candidates)
                if page == 1 and total_results > 0
                else None
            )
            knowledge_card = (
                KnowledgeEntitySchema(
                    entity_type=raw_kc.entity_type,
                    name=raw_kc.name,
                    description=raw_kc.description,
                    source_url=raw_kc.source_url,
                    source_domain=raw_kc.source_domain,
                    source_format=raw_kc.source_format,
                    facts=[KnowledgeFactSchema(label=lbl, value=val) for lbl, val in raw_kc.facts],
                    same_as=list(raw_kc.same_as),
                    image_url=raw_kc.image_url,
                    document_id=raw_kc.document_id,
                )
                if raw_kc is not None
                else None
            )
            total_pages = (
                max(1, math.ceil(total_results / resolved_page_size)) if total_results else 0
            )
            start_idx = (page - 1) * resolved_page_size
            page_slice = candidates[start_idx : start_idx + resolved_page_size]

            # Fetch deferred main_text for the paginated slice AND any clustered sibling items
            slice_ids = [cand.document.id for cand in page_slice]
            for cand in page_slice:
                cl_entry = cluster_by_primary_id.get(cand.document.id)
                if cl_entry:
                    slice_ids.extend(m.document.id for m in cl_entry[1])
            slice_ids = list(dict.fromkeys(slice_ids))
            main_texts: dict[int, str] = {}
            if slice_ids:
                for doc_id_val, text_val in session.execute(
                    select(Document.id, Document.main_text).where(Document.id.in_(slice_ids))
                ):
                    main_texts[int(doc_id_val)] = str(text_val or "")

            highlight_terms = set(parsed.all_positive_terms)

            def _build_result_item(
                cand: RetrievedCandidate, *, include_cluster: bool = True
            ) -> SearchResultItemSchema:
                doc = cand.document
                body_text = main_texts.get(doc.id, "")
                title_segs = build_highlighted_segments(
                    doc.title or doc.url,
                    highlight_terms=highlight_terms,
                    prefix_terms=parsed.prefix_terms,
                    analyzer=self.container.analyzer,
                    language=doc.language,
                )
                snippet_segs = build_highlighted_snippet(
                    body_text,
                    doc.meta_description,
                    highlight_terms=highlight_terms,
                    prefix_terms=parsed.prefix_terms,
                    analyzer=self.container.analyzer,
                    language=doc.language,
                )
                image_meta: ImageMetadataSchema | None = None
                try:
                    raw_imgs = json.loads(getattr(doc, "images_json", "[]") or "[]")
                    if isinstance(raw_imgs, list) and raw_imgs and isinstance(raw_imgs[0], dict):
                        first_img = raw_imgs[0]
                        img_url = str(first_img.get("image_url") or "")
                        if img_url:
                            encoded_img = quote(img_url, safe="")
                            proxy_url = (
                                f"{self.container.settings.api_prefix}/images/proxy?url="
                                f"{encoded_img}"
                                if self.container.settings.allow_image_proxy
                                else None
                            )
                            image_meta = ImageMetadataSchema(
                                image_url=img_url,
                                proxy_url=proxy_url,
                                alt_text=str(first_img.get("alt_text") or ""),
                                mime_type=(
                                    str(first_img["mime_type"])
                                    if first_img.get("mime_type")
                                    else None
                                ),
                                width=first_img.get("width"),
                                height=first_img.get("height"),
                                license=(
                                    str(first_img["license"]) if first_img.get("license") else None
                                ),
                                source_page_url=doc.url,
                                source_domain=cand.domain_host,
                            )
                except Exception:
                    image_meta = None
                code_meta: CodeSnippetSchema | None = None
                try:
                    raw_syms = json.loads(getattr(doc, "code_symbols_json", "[]") or "[]")
                    syms = [str(s) for s in raw_syms if isinstance(s, str)]
                except Exception:
                    syms = []
                if doc.doc_type in {"code", "docs"} or syms or doc.programming_lang:
                    excerpt_lines = body_text.splitlines()[:18]
                    code_meta = CodeSnippetSchema(
                        programming_lang=doc.programming_lang,
                        symbols=syms[:16],
                        snippet="\n".join(excerpt_lines)[:1200],
                        line_count=len(body_text.splitlines()) if body_text else 0,
                    )
                cl_info = cluster_by_primary_id.get(doc.id) if include_cluster else None
                cl_members = (
                    [_build_result_item(m, include_cluster=False) for m in cl_info[1]]
                    if cl_info
                    else []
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
                return SearchResultItemSchema(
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
                    image_meta=image_meta,
                    code_meta=code_meta,
                    cluster_id=cl_info[0] if cl_info else None,
                    cluster_members=cl_members,
                )

            results: list[SearchResultItemSchema] = [_build_result_item(c) for c in page_slice]
            cluster_schemas = [
                ResultClusterSchema(
                    cluster_id=cl.cluster_id,
                    topic_label=cl.topic_label,
                    primary_document_id=cl.primary.document.id,
                    member_count=len(cl.members),
                    members=[_build_result_item(m, include_cluster=False) for m in cl.members],
                )
                for cl in raw_clusters
                if any(c.document.id == cl.primary.document.id for c in page_slice)
            ]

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
            knowledge_card=knowledge_card,
            related_queries=related_queries,
            prf_terms=prf_items,
            clusters=cluster_schemas,
            clustered_count=clustered_count,
            facets=facets,
            results=results,
        )
        if not private_mode and cache_key:
            self.container.query_cache.set(cache_key, response)
        return response

    async def merge_federated_results(
        self,
        local_response: SearchResponseSchema,
        *,
        q: str,
        mode: str,
        vertical: str,
    ) -> SearchResponseSchema:
        """Query enabled trusted peers and fuse results via Reciprocal Rank Fusion."""
        from app.database.models import FederatedPeer
        from app.federation.client import PeerQueryTarget, fanout_federated_query

        with self.container.db.session() as session:
            peers = list(
                session.scalars(
                    select(FederatedPeer)
                    .where(FederatedPeer.enabled.is_(True))
                    .order_by(FederatedPeer.id.asc())
                )
            )
            targets = [
                PeerQueryTarget(
                    peer_id=p.id,
                    name=p.name,
                    base_url=p.base_url,
                    signing_alg=p.signing_alg,
                    secret_env_var=p.secret_env_var,
                    timeout_ms=p.timeout_ms,
                )
                for p in peers
            ]
        if not targets:
            return local_response
        fed_hits, queried, failed = await fanout_federated_query(
            self.container.settings,
            targets,
            query=q,
            mode=mode,
            vertical=vertical,
            page_size=local_response.page_size,
            breaker=self.container.federation_breaker,
            resolver=self.container.crawler_resolver,
            transport=self.container.crawler_transport,
        )
        self.container.metrics.record_federation(queried=queried, failed=failed)
        if not fed_hits:
            return local_response.model_copy(
                update={
                    "federated_used": True,
                    "federated_peers_queried": queried,
                    "federated_peers_failed": failed,
                }
            )
        seen_urls = {r.normalized_url for r in local_response.results}
        now_utc = datetime.now(UTC)
        merged = list(local_response.results)
        rrf_k = 60
        for hit in fed_hits:
            if hit.normalized_url in seen_urls:
                continue
            seen_urls.add(hit.normalized_url)
            merged.append(
                SearchResultItemSchema(
                    document_id=-(1000 + hit.peer_id * 100 + hit.peer_rank),
                    url=hit.url,
                    normalized_url=hit.normalized_url,
                    domain=hit.domain,
                    title=hit.title,
                    title_segments=[SnippetSegmentSchema(text=hit.title, highlighted=False)],
                    snippet_segments=[SnippetSegmentSchema(text=hit.snippet, highlighted=False)],
                    meta_description=hit.snippet,
                    doc_type="web",
                    crawled_at=now_utc,
                    word_count=len(hit.snippet.split()),
                    score=round(1.0 / (rrf_k + hit.peer_rank), 6),
                    federated_peer=hit.peer_name,
                )
            )
        return local_response.model_copy(
            update={
                "results": merged[: max(local_response.page_size, len(local_response.results))],
                "total_results": local_response.total_results
                + (len(merged) - len(local_response.results)),
                "federated_used": True,
                "federated_peers_queried": queried,
                "federated_peers_failed": failed,
            }
        )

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
            source_id = job.source_id
            job_owner_id = job.owner_id
            source_doc_type = "web"
            if source_id is not None:
                src_row = session.get(ContentSource, source_id)
                if src_row is not None and src_row.source_type in {"rss", "atom"}:
                    source_doc_type = "news"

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
                    doc_type=source_doc_type,
                    source_id=source_id,
                    collection_id=collection_id,
                    owner_id=(
                        job_owner_id
                        if self.container.settings.deployment_mode == "multi_user"
                        else None
                    ),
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
            if done_job is not None and source_id is not None:
                from sqlalchemy import func

                src_row = session.get(ContentSource, source_id)
                if src_row is not None:
                    src_row.doc_count = int(
                        session.scalar(
                            select(func.count(Document.id)).where(
                                Document.source_id == source_id,
                                Document.is_duplicate_of_id.is_(None),
                            )
                        )
                        or 0
                    )
                    src_row.last_synced_at = datetime.now(UTC)
                    src_row.status = (
                        "idle"
                        if done_job.status == "completed"
                        else ("error" if done_job.status == "failed" else done_job.status)
                    )
                    src_row.last_error = done_job.error_summary
                    if done_job.status == "failed":
                        src_row.consecutive_failures = int(src_row.consecutive_failures or 0) + 1
                    elif done_job.status in {"completed", "completed_with_errors"}:
                        src_row.consecutive_failures = 0
                        src_row.backoff_until = None
        if should_pagerank:

            def _refresh_pagerank_sync() -> None:
                with self.container.ingest_lock, self.container.db.session() as session:
                    rebuild_link_graph_and_pagerank(session)
                self.container.bump_corpus_revision()

            await asyncio.to_thread(_refresh_pagerank_sync)
