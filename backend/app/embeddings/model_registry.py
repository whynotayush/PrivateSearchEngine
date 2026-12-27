"""Declarative local ONNX model registry (no bundled weights, optional SHA-256 verification)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ModelRegistryEntry:
    """Metadata describing an optional locally downloaded bi-encoder or cross-encoder."""

    model_name: str
    kind: str  # bi_encoder | cross_encoder
    subdir: str
    tokenizer_type: str  # wordpiece | sentencepiece | bpe
    pooling: str  # cls | mean
    dimensions: int
    max_length: int
    query_prefix: str = ""
    passage_prefix: str = ""
    multilingual: bool = False
    expected_sha256: str | None = None


LOCAL_MODEL_REGISTRY: dict[str, ModelRegistryEntry] = {
    "BAAI/bge-small-en-v1.5": ModelRegistryEntry(
        model_name="BAAI/bge-small-en-v1.5",
        kind="bi_encoder",
        subdir="bge-small-en-v1.5",
        tokenizer_type="wordpiece",
        pooling="cls",
        dimensions=384,
        max_length=512,
        query_prefix="Represent this sentence for searching relevant passages: ",
        passage_prefix="",
        multilingual=False,
    ),
    "intfloat/multilingual-e5-small": ModelRegistryEntry(
        model_name="intfloat/multilingual-e5-small",
        kind="bi_encoder",
        subdir="multilingual-e5-small",
        tokenizer_type="sentencepiece",
        pooling="mean",
        dimensions=384,
        max_length=512,
        query_prefix="query: ",
        passage_prefix="passage: ",
        multilingual=True,
    ),
    "BAAI/bge-m3": ModelRegistryEntry(
        model_name="BAAI/bge-m3",
        kind="bi_encoder",
        subdir="bge-m3",
        tokenizer_type="sentencepiece",
        pooling="cls",
        dimensions=1024,
        max_length=512,
        query_prefix="",
        passage_prefix="",
        multilingual=True,
    ),
    "cross-encoder/ms-marco-MiniLM-L-6-v2": ModelRegistryEntry(
        model_name="cross-encoder/ms-marco-MiniLM-L-6-v2",
        kind="cross_encoder",
        subdir="cross-encoder",
        tokenizer_type="wordpiece",
        pooling="cls",
        dimensions=1,
        max_length=256,
        multilingual=False,
    ),
}


def resolve_model_dir(cache_dir: Path, model_name: str) -> Path:
    """Resolve model subdirectory safely (falls back to flat cache_dir if model.onnx is there)."""
    entry = LOCAL_MODEL_REGISTRY.get(model_name)
    if entry is not None:
        candidate = cache_dir / entry.subdir
        if candidate.exists():
            return candidate
    safe_slug = model_name.replace("/", "__").replace("..", "")
    slug_dir = cache_dir / safe_slug
    if slug_dir.exists():
        return slug_dir
    return cache_dir


def verify_model_file_sha256(path: Path, expected_sha256: str | None) -> bool:
    """Verify local ONNX model weight SHA-256 when an expected digest is configured."""
    if not expected_sha256:
        return True
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower() == expected_sha256.strip().lower()
