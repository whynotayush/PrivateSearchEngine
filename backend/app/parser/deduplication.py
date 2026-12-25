"""Exact (SHA-256) and near-duplicate (64-bit SimHash) document deduplication."""

from __future__ import annotations

import hashlib
import re

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 hex digest of whitespace-normalized lowercase text."""
    normalized = " ".join(text.lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _token_hash64(feature: str) -> int:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=False)


def compute_simhash(text: str, *, ngram_size: int = 2) -> str:
    """Compute 64-bit SimHash returned as a 16-character lowercase hex string.

    Uses word n-gram shingles weighted equally so near-identical documents produce
    small Hamming distances while distinct documents produce ~32-bit distances.
    """
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return "0" * 16

    if len(tokens) < ngram_size:
        shingles = tokens
    else:
        shingles = [
            " ".join(tokens[i : i + ngram_size]) for i in range(len(tokens) - ngram_size + 1)
        ]

    weights = [0] * 64
    for shingle in shingles:
        h = _token_hash64(shingle)
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1

    fingerprint = 0
    for bit, weight in enumerate(weights):
        if weight > 0:
            fingerprint |= 1 << bit
    return f"{fingerprint:016x}"


def simhash_hamming_distance(hex_a: str, hex_b: str) -> int:
    """Return bit Hamming distance between two 64-bit hex SimHash fingerprints."""
    int_a = int(hex_a, 16)
    int_b = int(hex_b, 16)
    return (int_a ^ int_b).bit_count()


def is_near_duplicate(hex_a: str, hex_b: str, *, max_distance: int = 3) -> bool:
    """Return True if two non-zero SimHash fingerprints fall within max_distance bits."""
    if hex_a == "0" * 16 or hex_b == "0" * 16:
        return False
    return simhash_hamming_distance(hex_a, hex_b) <= max_distance
