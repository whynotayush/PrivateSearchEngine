"""Dependency container binding settings, DB, index backends, embeddings, and retrievers."""

from __future__ import annotations

import asyncio
import logging
import threading

import httpx

from app.config import Settings, get_settings
from app.database.backends import (
    FullTextBackend,
    SQLiteFullTextBackend,
    create_full_text_backend,
)
from app.database.models import ApplicationSettings
from app.database.repositories import SettingsRepository
from app.database.session import DatabaseManager
from app.embeddings.embedding_generator import EmbeddingGenerator
from app.embeddings.model_manager import EmbeddingProvider, ModelManager
from app.embeddings.vector_store import VectorStore
from app.indexing.document_indexer import DocumentIndexer
from app.indexing.fts_index import SQLiteFTS5Index
from app.indexing.index_manager import IndexManager
from app.indexing.inverted_index import CustomInvertedIndex
from app.indexing.tokenizer import TextAnalyzer
from app.ranking.ranking_engine import RankingEngine, RankingWeights
from app.ranking.reranker import OnnxCrossEncoderReranker, ProximityReranker, RerankerBackend
from app.retrieval.hybrid_retriever import HybridRetriever
from app.retrieval.keyword_retriever import KeywordRetriever
from app.retrieval.query_cache import QueryResultCache
from app.retrieval.semantic_retriever import SemanticRetriever
from app.security.network_safety import DNSResolver
from app.services.metrics import MetricsRegistry

logger = logging.getLogger(__name__)


class AppContainer:
    """Centralized dependency container attached to FastAPI app.state."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        db: DatabaseManager | None = None,
        custom_embedding_provider: EmbeddingProvider | None = None,
        crawler_transport: httpx.AsyncBaseTransport | None = None,
        crawler_resolver: DNSResolver | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._custom_embedding_provider = custom_embedding_provider
        self.db = db or DatabaseManager(self.settings)
        if self.settings.auto_create_schema:
            self.db.create_schema()

        self.analyzer = TextAnalyzer(
            enable_stemming=self.settings.enable_stemming,
            remove_stopwords=True,
        )
        self.vector_store = VectorStore(ann_threshold=self.settings.vector_ann_threshold)
        self.inverted_index = CustomInvertedIndex(self.analyzer)
        self.ft_backend: FullTextBackend = create_full_text_backend(self.settings.database_url)
        self.fts_index = (
            self.ft_backend.raw_fts
            if isinstance(self.ft_backend, SQLiteFullTextBackend)
            else SQLiteFTS5Index()
        )
        self.document_indexer = DocumentIndexer(
            inverted_index=self.inverted_index,
            fts_index=self.fts_index,
            ft_backend=self.ft_backend,
            vector_store=self.vector_store,
        )
        self.index_manager = IndexManager(
            inverted_index=self.inverted_index,
            fts_index=self.fts_index,
            ft_backend=self.ft_backend,
            vector_store=self.vector_store,
        )

        self.model_manager = ModelManager(self.settings, custom_provider=custom_embedding_provider)
        self.embedding_generator = EmbeddingGenerator(self.model_manager)

        self.crawler_transport = crawler_transport
        self.crawler_resolver = crawler_resolver
        from app.federation.circuit_breaker import PeerCircuitBreaker
        from app.federation.signing import NonceReplayCache

        self.metrics = MetricsRegistry()
        self.federation_breaker = PeerCircuitBreaker(
            fail_threshold=self.settings.federation_circuit_fail_threshold,
            reset_seconds=float(self.settings.federation_circuit_reset_seconds),
        )
        self.federation_nonce_cache = NonceReplayCache()
        self.query_cache = QueryResultCache()
        self.ingest_lock = threading.Lock()
        self._embedding_lock = threading.Lock()
        self._corpus_revision: int = 1
        self._reranker_cache: dict[str, RerankerBackend] = {}
        self.active_crawl_tasks: set[asyncio.Task[None]] = set()
        self.crawl_semaphore = asyncio.Semaphore(2)
        self.worker_stop_event = asyncio.Event()
        self.worker_task: asyncio.Task[int] | None = None

        with self.db.session() as session:
            app_settings = SettingsRepository(session).get_or_create(self.settings)
            self.sync_runtime_settings(
                bm25_k1=app_settings.bm25_k1,
                bm25_b=app_settings.bm25_b,
                rrf_k=app_settings.rrf_k,
                keyword_weight=app_settings.keyword_weight,
                semantic_weight=app_settings.semantic_weight,
                freshness_weight=app_settings.freshness_weight,
                pagerank_weight=app_settings.pagerank_weight,
                anchor_weight=app_settings.anchor_weight,
            )
            self.refresh_embedding_settings(
                embeddings_enabled=app_settings.embeddings_enabled,
                embedding_model_name=app_settings.embedding_model_name,
            )

    @property
    def corpus_revision(self) -> str:
        from app.database.repositories import IndexMetadataRepository

        try:
            with self.db.session() as session:
                persisted = IndexMetadataRepository(session).get_corpus_revision()
                if persisted > self._corpus_revision:
                    self._corpus_revision = persisted
        except Exception as exc:
            logger.debug("Could not read persisted corpus revision: %s", exc)
        return str(self._corpus_revision)

    def bump_corpus_revision(self) -> None:
        """Invalidate query and vector caches across processes after corpus/ranking mutations."""
        from app.database.repositories import IndexMetadataRepository

        self._corpus_revision += 1
        try:
            with self.db.session() as session:
                persisted = IndexMetadataRepository(session).bump_corpus_revision()
                self._corpus_revision = max(self._corpus_revision, persisted)
        except Exception as exc:
            logger.debug("Could not persist bumped corpus revision: %s", exc)
        self.query_cache.clear()

    async def cancel_active_crawls(self) -> None:
        """Stop embedded worker gracefully (draining thread ops) and cancel active crawl tasks."""
        self.worker_stop_event.set()
        if self.worker_task is not None and not self.worker_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self.worker_task), timeout=5.0)
            except TimeoutError:
                self.worker_task.cancel()
                await asyncio.gather(self.worker_task, return_exceptions=True)
        self.worker_task = None
        if not self.active_crawl_tasks:
            return
        tasks = list(self.active_crawl_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.active_crawl_tasks.clear()

    def sync_runtime_settings(
        self,
        *,
        bm25_k1: float,
        bm25_b: float,
        rrf_k: int,
        keyword_weight: float,
        semantic_weight: float,
        freshness_weight: float,
        pagerank_weight: float = 0.15,
        anchor_weight: float = 0.25,
    ) -> RankingEngine:
        weights = RankingWeights(
            bm25_k1=bm25_k1,
            bm25_b=bm25_b,
            rrf_k=rrf_k,
            keyword_weight=keyword_weight,
            semantic_weight=semantic_weight,
            freshness_weight=freshness_weight,
            pagerank_weight=pagerank_weight,
            anchor_weight=anchor_weight,
        )
        return RankingEngine(weights)

    def build_reranker(self, mode: str) -> RerankerBackend | None:
        """Return cached second-stage reranker backend to avoid per-request ONNX reloads."""
        normalized = mode.lower().strip()
        if normalized not in {"proximity", "onnx_cross_encoder"}:
            return None
        cached = self._reranker_cache.get(normalized)
        if cached is not None:
            return cached
        backend: RerankerBackend
        if normalized == "proximity":
            backend = ProximityReranker(self.inverted_index)
        else:
            backend = OnnxCrossEncoderReranker(self.settings.embedding_cache_dir / "cross-encoder")
        self._reranker_cache[normalized] = backend
        return backend

    def refresh_embedding_settings(
        self, *, embeddings_enabled: bool, embedding_model_name: str
    ) -> None:
        """Apply persisted embedding toggles dynamically without requiring process restart."""
        updated = self.settings.model_copy(
            update={
                "embeddings_enabled": embeddings_enabled,
                "embedding_model_name": embedding_model_name,
            }
        )
        with self._embedding_lock:
            current_settings = self.model_manager.settings
            if (
                current_settings.embeddings_enabled == updated.embeddings_enabled
                and current_settings.embedding_model_name == updated.embedding_model_name
            ):
                return
            self.model_manager = ModelManager(
                updated,
                custom_provider=self._custom_embedding_provider,
            )
            self.embedding_generator = EmbeddingGenerator(self.model_manager)
            self.vector_store.invalidate_cache()

    def build_retriever(self, app_settings: ApplicationSettings | None = None) -> HybridRetriever:
        """Build a HybridRetriever using provided or current persisted ApplicationSettings."""
        if app_settings is None:
            with self.db.session() as session:
                app_settings = SettingsRepository(session).get_or_create(self.settings)
                ranking_engine = self.sync_runtime_settings(
                    bm25_k1=app_settings.bm25_k1,
                    bm25_b=app_settings.bm25_b,
                    rrf_k=app_settings.rrf_k,
                    keyword_weight=app_settings.keyword_weight,
                    semantic_weight=app_settings.semantic_weight,
                    freshness_weight=app_settings.freshness_weight,
                    pagerank_weight=app_settings.pagerank_weight,
                    anchor_weight=app_settings.anchor_weight,
                )
        else:
            ranking_engine = self.sync_runtime_settings(
                bm25_k1=app_settings.bm25_k1,
                bm25_b=app_settings.bm25_b,
                rrf_k=app_settings.rrf_k,
                keyword_weight=app_settings.keyword_weight,
                semantic_weight=app_settings.semantic_weight,
                freshness_weight=app_settings.freshness_weight,
                pagerank_weight=app_settings.pagerank_weight,
                anchor_weight=app_settings.anchor_weight,
            )

        kw_retriever = KeywordRetriever(
            inverted_index=self.inverted_index,
            analyzer=self.analyzer,
            ranking_engine=ranking_engine,
            ft_backend=self.ft_backend,
            postgres_fts_language=self.settings.postgres_fts_language,
        )
        sem_retriever = SemanticRetriever(
            model_manager=self.model_manager,
            vector_store=self.vector_store,
            ranking_engine=ranking_engine,
            ft_backend=self.ft_backend,
        )
        return HybridRetriever(
            keyword_retriever=kw_retriever,
            semantic_retriever=sem_retriever,
            model_manager=self.model_manager,
            ranking_engine=ranking_engine,
        )
