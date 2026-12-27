"""Per-peer closed/open/half-open circuit breaker protecting federated search latency."""

from __future__ import annotations

import time
from dataclasses import dataclass
from threading import Lock


@dataclass
class _PeerState:
    failures: int = 0
    opened_at: float | None = None


class PeerCircuitBreaker:
    """Thread-safe per-peer circuit breaker avoiding cascading stalls on dead peers."""

    def __init__(self, *, fail_threshold: int = 3, reset_seconds: float = 30.0) -> None:
        self.fail_threshold = max(1, fail_threshold)
        self.reset_seconds = max(1.0, reset_seconds)
        self._states: dict[int, _PeerState] = {}
        self._lock = Lock()

    def allow_request(self, peer_id: int) -> bool:
        now = time.monotonic()
        with self._lock:
            st = self._states.get(peer_id)
            if st is None or st.opened_at is None:
                return True
            # Half-open probe permitted once reset window elapses
            return (now - st.opened_at) >= self.reset_seconds

    def record_success(self, peer_id: int) -> None:
        with self._lock:
            self._states[peer_id] = _PeerState(failures=0, opened_at=None)

    def record_failure(self, peer_id: int) -> None:
        now = time.monotonic()
        with self._lock:
            st = self._states.setdefault(peer_id, _PeerState())
            st.failures += 1
            if st.failures >= self.fail_threshold:
                st.opened_at = now
