"""Time-decay freshness scoring helper."""

from __future__ import annotations

import math
from datetime import UTC, datetime


def compute_freshness_score(
    published_at: datetime | None,
    crawled_at: datetime | None,
    *,
    now: datetime | None = None,
    half_life_days: float = 180.0,
) -> float:
    """Compute bounded freshness score in [0.0, 1.0] using exponential half-life decay."""
    reference = published_at or crawled_at
    if reference is None:
        return 0.0

    current = now or datetime.now(UTC)
    ref_utc = reference if reference.tzinfo is not None else reference.replace(tzinfo=UTC)
    cur_utc = current if current.tzinfo is not None else current.replace(tzinfo=UTC)

    age_seconds = max(0.0, (cur_utc - ref_utc).total_seconds())
    age_days = age_seconds / 86_400.0
    if half_life_days <= 0.0:
        return 1.0 if age_days == 0.0 else 0.0
    score = math.pow(0.5, age_days / half_life_days)
    return round(min(1.0, max(0.0, score)), 6)
