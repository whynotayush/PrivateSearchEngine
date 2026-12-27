"""Canonical request signing & replay-safe verification (HMAC-SHA256 stdlib + optional Ed25519)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import time
from collections import OrderedDict
from threading import Lock
from typing import Any

_MAX_REPLAY_WINDOW_SECONDS = 60
_MAX_NONCE_CACHE = 10_000


class NonceReplayCache:
    """Bounded thread-safe nonce cache preventing replay attacks within the signing window."""

    def __init__(self, max_entries: int = _MAX_NONCE_CACHE) -> None:
        self._max_entries = max_entries
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = Lock()

    def record_if_new(
        self, nonce: str, *, ttl_seconds: int = _MAX_REPLAY_WINDOW_SECONDS * 2
    ) -> bool:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, exp in self._seen.items() if exp <= now]
            for k in expired:
                self._seen.pop(k, None)
            if nonce in self._seen:
                return False
            while len(self._seen) >= self._max_entries:
                self._seen.popitem(last=False)
            self._seen[nonce] = now + ttl_seconds
            return True


def build_canonical_payload(
    *, method: str, path: str, timestamp: str, nonce: str, body: bytes
) -> bytes:
    body_sha = hashlib.sha256(body).hexdigest()
    return f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{body_sha}".encode()


def sign_hmac_sha256(secret: str, canonical: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_hmac_sha256(secret: str, canonical: bytes, signature_hex: str) -> bool:
    if not secret or not signature_hex:
        return False
    expected = sign_hmac_sha256(secret, canonical)
    return hmac.compare_digest(expected, signature_hex.strip().lower())


def sign_ed25519(private_key_pem: str, canonical: bytes) -> str:
    try:
        ser_mod: Any = importlib.import_module("cryptography.hazmat.primitives.serialization")
    except ImportError as exc:
        raise RuntimeError(
            "Optional dependency 'cryptography' is required for Ed25519 federation signing."
        ) from exc
    key = ser_mod.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    sig_bytes = key.sign(canonical)
    return base64.b64encode(sig_bytes).decode("ascii")


def verify_ed25519(public_key_pem: str, canonical: bytes, signature_b64: str) -> bool:
    if not public_key_pem or not signature_b64:
        return False
    try:
        ser_mod: Any = importlib.import_module("cryptography.hazmat.primitives.serialization")
        key = ser_mod.load_pem_public_key(public_key_pem.encode("utf-8"))
        sig_bytes = base64.b64decode(signature_b64.strip(), validate=True)
        key.verify(sig_bytes, canonical)
        return True
    except Exception:
        return False


def public_key_fingerprint(pem_or_secret: str) -> str:
    return hashlib.sha256(pem_or_secret.strip().encode("utf-8")).hexdigest()[:16]


def is_timestamp_fresh(
    timestamp_str: str, *, max_skew_seconds: int = _MAX_REPLAY_WINDOW_SECONDS
) -> bool:
    try:
        ts = int(timestamp_str)
    except (TypeError, ValueError):
        return False
    return abs(int(time.time()) - ts) <= max_skew_seconds
