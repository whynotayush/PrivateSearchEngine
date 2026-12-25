"""PostgreSQL tsvector GIN full-text retriever adapter."""

from __future__ import annotations

from datetime import UTC, datetime, time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.retrieval.keyword_retriever import SearchFilters

_POSTGRES_FTS_SQL = text(
    """
    SELECT d.id, ts_rank_cd(d.search_tsv, websearch_to_tsquery('english', :q)) AS rank
    FROM documents d
    JOIN domains dom ON dom.id = d.domain_id
    WHERE d.is_duplicate_of_id IS NULL
      AND d.search_tsv @@ websearch_to_tsquery('english', :q)
      AND (CAST(:domain AS text) IS NULL OR dom.host = :domain OR dom.host LIKE :domain_suffix)
      AND (CAST(:language AS text) IS NULL OR d.language = :language)
      AND (
        CAST(:date_from AS timestamptz) IS NULL
        OR d.published_at >= :date_from
        OR (d.published_at IS NULL AND d.crawled_at >= :date_from)
      )
      AND (
        CAST(:date_to AS timestamptz) IS NULL
        OR d.published_at <= :date_to
        OR (d.published_at IS NULL AND d.crawled_at <= :date_to)
      )
    ORDER BY rank DESC, d.id ASC
    LIMIT :limit
    """
)


class PostgresFtsRetriever:
    """Queries documents.search_tsv using websearch_to_tsquery and ts_rank_cd."""

    def search(
        self,
        session: Session,
        *,
        query_text: str,
        filters: SearchFilters | None = None,
        limit: int = 100,
    ) -> list[tuple[int, float]]:
        cleaned = query_text.strip()
        if not cleaned:
            return []
        domain = filters.domain.lower() if (filters and filters.domain) else None
        language = filters.language.lower() if (filters and filters.language) else None
        date_from = (
            datetime.combine(filters.date_from, time.min, tzinfo=UTC)
            if (filters and filters.date_from is not None)
            else None
        )
        date_to = (
            datetime.combine(filters.date_to, time.max, tzinfo=UTC)
            if (filters and filters.date_to is not None)
            else None
        )
        rows = session.execute(
            _POSTGRES_FTS_SQL,
            {
                "q": cleaned,
                "domain": domain,
                "domain_suffix": f"%.{domain}" if domain else None,
                "language": language,
                "date_from": date_from,
                "date_to": date_to,
                "limit": min(max(limit, 1), 500),
            },
        )
        return [(int(row[0]), float(row[1])) for row in rows]
