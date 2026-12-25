"""Pluggable embedding model management with graceful offline/disabled degradation."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from app.config import Settings

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def l2_normalize_matrix(vectors: NDArray[np.float32]) -> NDArray[np.float32]:
    """Normalize rows of a 2D float32 matrix to unit L2 norm."""
    if vectors.size == 0:
        return vectors.astype(np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    safe_norms = np.maximum(norms, np.float32(1e-12))
    return (vectors / safe_norms).astype(np.float32)


def l2_normalize_vector(vector: NDArray[np.float32]) -> NDArray[np.float32]:
    """Normalize a 1D float32 vector to unit L2 norm."""
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        return vector.astype(np.float32)
    return (vector / np.float32(norm)).astype(np.float32)


@dataclass(frozen=True, slots=True)
class ModelStatus:
    """Observable runtime state of optional semantic embeddings."""

    enabled: bool
    available: bool
    provider: str
    model_name: str
    model_version: str
    dimensions: int
    reason: str | None = None


class EmbeddingProvider(Protocol):
    """Protocol implemented by embedding backends."""

    model_name: str
    model_version: str
    dimensions: int

    def is_available(self) -> bool: ...
    def embed_texts(self, texts: list[str]) -> NDArray[np.float32]: ...


class DisabledEmbeddingProvider:
    """No-op provider used when semantic search is disabled."""

    def __init__(self, model_name: str = "none", model_version: str = "0") -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.dimensions = 0

    def is_available(self) -> bool:
        return False

    def embed_texts(self, texts: list[str]) -> NDArray[np.float32]:
        raise RuntimeError("Semantic embeddings are disabled.")


class DeterministicNgramEmbeddingProvider:
    """Deterministic lightweight vector projection provider for offline CI & reproducible testing.

    Not a neural language model; projects word + character 3-gram hashes into a fixed
    128-dimensional unit-normalized float32 space via NumPy.
    """

    def __init__(
        self,
        *,
        model_name: str = "deterministic-ngram-128",
        model_version: str = "1",
        dimensions: int = 128,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.dimensions = dimensions

    def is_available(self) -> bool:
        return True

    def embed_texts(self, texts: list[str]) -> NDArray[np.float32]:
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        matrix = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row_idx, text in enumerate(texts):
            tokens = _WORD_RE.findall(text.lower())
            features: list[tuple[str, float]] = [(tok, 1.5) for tok in tokens]
            for tok in tokens:
                padded = f"<{tok}>"
                for i in range(max(0, len(padded) - 2)):
                    features.append((padded[i : i + 3], 0.5))
            for feat, weight in features:
                digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
                h = int.from_bytes(digest, "big")
                bucket = h % self.dimensions
                sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
                matrix[row_idx, bucket] += np.float32(sign * weight)
        return l2_normalize_matrix(matrix)


class FastEmbedProvider:
    """Optional FastEmbed ONNX provider loaded lazily only when enabled and installed."""

    def __init__(
        self,
        *,
        model_name: str,
        model_version: str,
        cache_dir: Path,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.cache_dir = cache_dir
        self.dimensions = 384
        self._model: object | None = None
        self._load_error: str | None = None

    def _ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._load_error is not None:
            return False
        try:
            from fastembed import TextEmbedding

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            model = TextEmbedding(model_name=self.model_name, cache_dir=str(self.cache_dir))
            sample = next(iter(model.embed(["dimension probe"])))
            self.dimensions = int(len(sample))
            self._model = model
            return True
        except Exception as exc:
            self._load_error = f"FastEmbed unavailable: {exc}"
            logger.warning(
                "FastEmbed initialization failed; continuing without embeddings: %s", exc
            )
            return False

    def is_available(self) -> bool:
        return self._ensure_loaded()

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def embed_texts(self, texts: list[str]) -> NDArray[np.float32]:
        if not self._ensure_loaded() or self._model is None:
            raise RuntimeError(self._load_error or "FastEmbed model is not loaded")
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        vectors = list(self._model.embed(texts))  # type: ignore[attr-defined]
        arr = np.asarray(vectors, dtype=np.float32)
        return l2_normalize_matrix(arr)


class ModelManager:
    """Coordinates optional embedding provider lifecycle and model version metadata."""

    def __init__(
        self, settings: Settings, custom_provider: EmbeddingProvider | None = None
    ) -> None:
        self.settings = settings
        self._provider: EmbeddingProvider
        self._reason: str | None = None

        if custom_provider is not None:
            self._provider = custom_provider
        elif not settings.embeddings_enabled or settings.embedding_provider == "none":
            self._provider = DisabledEmbeddingProvider(
                model_name=settings.embedding_model_name,
                model_version=settings.embedding_model_version,
            )
            self._reason = "Semantic embeddings disabled by configuration."
        elif settings.embedding_provider == "hash_test":
            self._provider = DeterministicNgramEmbeddingProvider(
                model_name=f"{settings.embedding_model_name}#ngram-test",
                model_version=settings.embedding_model_version,
            )
        elif settings.embedding_provider == "fastembed":
            self._provider = FastEmbedProvider(
                model_name=settings.embedding_model_name,
                model_version=settings.embedding_model_version,
                cache_dir=settings.embedding_cache_dir,
            )
        elif settings.embedding_provider == "onnx_local":
            from app.embeddings.onnx_provider import ONNXTransformerEmbeddingProvider

            self._provider = ONNXTransformerEmbeddingProvider(
                model_name=settings.embedding_model_name,
                model_version=settings.embedding_model_version,
                model_dir=settings.embedding_cache_dir,
            )
        else:
            self._provider = DisabledEmbeddingProvider()
            self._reason = f"Unknown embedding provider '{settings.embedding_provider}'."

    @property
    def provider(self) -> EmbeddingProvider:
        return self._provider

    def status(self) -> ModelStatus:
        available = self._provider.is_available() if self.settings.embeddings_enabled else False
        reason = self._reason
        if not available and hasattr(self._provider, "load_error"):
            reason = getattr(self._provider, "load_error", reason)
        return ModelStatus(
            enabled=self.settings.embeddings_enabled,
            available=available,
            provider=self.settings.embedding_provider,
            model_name=self._provider.model_name,
            model_version=self._provider.model_version,
            dimensions=self._provider.dimensions if available else 0,
            reason=reason,
        )
