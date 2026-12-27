"""In-memory non-PII operational metrics and Prometheus text exposition formatter."""

from __future__ import annotations

from collections import defaultdict
from threading import Lock

_DURATION_BUCKETS_MS = (5.0, 10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 5000.0)


class MetricsRegistry:
    """Thread-safe aggregate counters & histograms (never stores queries, URLs, or secrets)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._search_requests: dict[str, int] = defaultdict(int)
        self._search_duration_ms_sum: float = 0.0
        self._search_duration_ms_count: int = 0
        self._duration_buckets: dict[float, int] = {b: 0 for b in _DURATION_BUCKETS_MS}
        self._http_requests: dict[str, int] = defaultdict(int)
        self._federation_queries: dict[str, int] = defaultdict(int)

    def record_search(self, mode: str, duration_ms: float) -> None:
        safe_mode = mode if mode in {"keyword", "semantic", "hybrid"} else "other"
        dur = max(0.0, duration_ms)
        with self._lock:
            self._search_requests[safe_mode] += 1
            self._search_duration_ms_sum += dur
            self._search_duration_ms_count += 1
            for bound in _DURATION_BUCKETS_MS:
                if dur <= bound:
                    self._duration_buckets[bound] += 1

    def record_http_status(self, status_code: int) -> None:
        cls = f"{status_code // 100}xx" if 100 <= status_code < 600 else "other"
        with self._lock:
            self._http_requests[cls] += 1

    def record_federation(self, *, queried: int, failed: int) -> None:
        with self._lock:
            self._federation_queries["ok"] += max(0, queried - failed)
            self._federation_queries["failed"] += max(0, failed)

    def render_prometheus(
        self,
        *,
        total_documents: int,
        fts5_documents: int,
        vocabulary_size: int,
        postings_count: int,
        embeddings_available: bool,
        crawl_jobs_by_status: dict[str, int],
        queue_counts: dict[str, int] | None = None,
        active_workers: int = 0,
        last_backup_age_seconds: float | None = None,
        ft_dialect: str = "sqlite",
    ) -> str:
        with self._lock:
            search_counts = dict(self._search_requests)
            dur_sum = self._search_duration_ms_sum
            dur_count = self._search_duration_ms_count
            buckets = dict(self._duration_buckets)
            http_counts = dict(self._http_requests)
            fed_counts = dict(self._federation_queries)

        ft_help = (
            "Rows mirrored in SQLite FTS5."
            if ft_dialect == "sqlite"
            else "Canonical documents indexed in PostgreSQL tsvector."
        )
        lines = [
            "# HELP pse_indexed_documents Canonical documents in custom inverted index.",
            "# TYPE pse_indexed_documents gauge",
            f"pse_indexed_documents {total_documents}",
            f"# HELP pse_fts5_documents {ft_help}",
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
            "# HELP pse_workers_active Workers with fresh heartbeat timestamps.",
            "# TYPE pse_workers_active gauge",
            f"pse_workers_active {active_workers}",
            "# HELP pse_search_requests_total Search requests executed by effective mode.",
            "# TYPE pse_search_requests_total counter",
        ]
        for mode_key in ("keyword", "semantic", "hybrid", "other"):
            val = search_counts.get(mode_key, 0)
            if val > 0 or mode_key in {"keyword", "semantic", "hybrid"}:
                lines.append(f'pse_search_requests_total{{mode="{mode_key}"}} {val}')

        lines.extend(
            [
                "# HELP pse_search_duration_ms Search latency histogram in milliseconds.",
                "# TYPE pse_search_duration_ms histogram",
            ]
        )
        for bound in _DURATION_BUCKETS_MS:
            lines.append(f'pse_search_duration_ms_bucket{{le="{bound:g}"}} {buckets[bound]}')
        lines.extend(
            [
                f'pse_search_duration_ms_bucket{{le="+Inf"}} {dur_count}',
                f"pse_search_duration_ms_sum {dur_sum:.3f}",
                f"pse_search_duration_ms_count {dur_count}",
                "# HELP pse_http_requests_total Aggregate HTTP responses by status class.",
                "# TYPE pse_http_requests_total counter",
            ]
        )
        for cls in ("2xx", "3xx", "4xx", "5xx"):
            val_http = http_counts.get(cls, 0)
            lines.append(f'pse_http_requests_total{{status_class="{cls}"}} {val_http}')
        lines.extend(
            [
                "# HELP pse_federation_peer_calls_total Outbound federation calls by outcome.",
                "# TYPE pse_federation_peer_calls_total counter",
                f'pse_federation_peer_calls_total{{outcome="ok"}} {fed_counts.get("ok", 0)}',
                f'pse_federation_peer_calls_total{{outcome="failed"}}'
                f" {fed_counts.get('failed', 0)}",
            ]
        )
        if last_backup_age_seconds is not None:
            lines.extend(
                [
                    "# HELP pse_last_backup_age_seconds Seconds since last verified backup.",
                    "# TYPE pse_last_backup_age_seconds gauge",
                    f"pse_last_backup_age_seconds {max(0.0, last_backup_age_seconds):.1f}",
                ]
            )
        if queue_counts:
            lines.extend(
                [
                    "# HELP pse_crawl_queue_items Crawl queue rows grouped by status.",
                    "# TYPE pse_crawl_queue_items gauge",
                ]
            )
            for qk in sorted(queue_counts):
                safe_q = "".join(ch for ch in qk if ch.isalnum() or ch == "_") or "unknown"
                lines.append(f'pse_crawl_queue_items{{status="{safe_q}"}} {queue_counts[qk]}')

        lines.extend(
            [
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
