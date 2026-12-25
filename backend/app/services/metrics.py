"""In-memory non-PII operational metrics and Prometheus text exposition formatter."""

from __future__ import annotations

from collections import defaultdict
from threading import Lock


class MetricsRegistry:
    """Thread-safe aggregate counters (never stores queries, URLs, or secrets)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._search_requests: dict[str, int] = defaultdict(int)
        self._search_duration_ms_sum: float = 0.0
        self._search_duration_ms_count: int = 0

    def record_search(self, mode: str, duration_ms: float) -> None:
        safe_mode = mode if mode in {"keyword", "semantic", "hybrid"} else "other"
        with self._lock:
            self._search_requests[safe_mode] += 1
            self._search_duration_ms_sum += max(0.0, duration_ms)
            self._search_duration_ms_count += 1

    def render_prometheus(
        self,
        *,
        total_documents: int,
        fts5_documents: int,
        vocabulary_size: int,
        postings_count: int,
        embeddings_available: bool,
        crawl_jobs_by_status: dict[str, int],
    ) -> str:
        with self._lock:
            search_counts = dict(self._search_requests)
            dur_sum = self._search_duration_ms_sum
            dur_count = self._search_duration_ms_count

        lines = [
            "# HELP pse_indexed_documents Canonical documents in custom inverted index.",
            "# TYPE pse_indexed_documents gauge",
            f"pse_indexed_documents {total_documents}",
            "# HELP pse_fts5_documents Rows mirrored in SQLite FTS5.",
            "# TYPE pse_fts5_documents gauge",
            f"pse_fts5_documents {fts5_documents}",
            "# HELP pse_vocabulary_terms Unique normalized terms in vocabulary_terms.",
            "# TYPE pse_vocabulary_terms gauge",
            f"pse_vocabulary_terms {vocabulary_size}",
            "# HELP pse_postings_total Total term-document posting rows.",
            "# TYPE pse_postings_total gauge",
            f"pse_postings_total {postings_count}",
            "# HELP pse_embeddings_available Whether optional local embeddings are active.",
            "# TYPE pse_embeddings_available gauge",
            f"pse_embeddings_available {1 if embeddings_available else 0}",
            "# HELP pse_search_requests_total Search requests executed by effective mode.",
            "# TYPE pse_search_requests_total counter",
        ]
        for mode_key in ("keyword", "semantic", "hybrid", "other"):
            val = search_counts.get(mode_key, 0)
            if val > 0 or mode_key in {"keyword", "semantic", "hybrid"}:
                lines.append(f'pse_search_requests_total{{mode="{mode_key}"}} {val}')

        lines.extend(
            [
                "# HELP pse_search_duration_ms_sum Cumulative search latency in milliseconds.",
                "# TYPE pse_search_duration_ms_sum counter",
                f"pse_search_duration_ms_sum {dur_sum:.3f}",
                "# HELP pse_search_duration_ms_count Total timed search requests.",
                "# TYPE pse_search_duration_ms_count counter",
                f"pse_search_duration_ms_count {dur_count}",
                "# HELP pse_crawl_jobs_total Persisted crawl jobs grouped by status.",
                "# TYPE pse_crawl_jobs_total gauge",
            ]
        )
        for status_key in sorted(crawl_jobs_by_status):
            safe_status = "".join(ch for ch in status_key if ch.isalnum() or ch == "_") or "unknown"
            lines.append(
                f'pse_crawl_jobs_total{{status="{safe_status}"}} {crawl_jobs_by_status[status_key]}'
            )
        return "\n".join(lines) + "\n"
