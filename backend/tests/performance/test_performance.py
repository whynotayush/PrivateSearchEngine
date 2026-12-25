"""Performance regression tests verifying synthetic benchmark metrics run cleanly."""

from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[3] / "benchmarks"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from run_benchmarks import run_benchmark  # noqa: E402


def test_synthetic_benchmark_measures_latency_and_size() -> None:
    report = run_benchmark(doc_count=60, query_iterations=18)
    dataset = report["dataset"]
    latency = report["latency_ms"]
    footprint = report["footprint"]

    assert isinstance(dataset, dict)
    assert isinstance(latency, dict)
    assert isinstance(footprint, dict)
    assert dataset["documents"] == 60
    assert latency["keyword_p50"] > 0.0
    assert latency["keyword_p95"] >= latency["keyword_p50"]
    assert latency["hybrid_p95"] >= latency["hybrid_p50"]
    assert footprint["sqlite_index_bytes"] > 0
