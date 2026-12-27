"""PostgreSQL tsvector GIN full-text retriever adapter with full tenant & vertical parity."""

from __future__ import annotations

from datetime import UTC, datetime, time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.retrieval.keyword_retriever import SearchFilters

_ALLOWED_PG_CONFIGS = frozenset(
    {"english", "simple", "spanish", "french", "german", "portuguese", "italian"}
)

_POSTGRES_FTS_SQL = text(
    """
    SELECT d.id, ts_rank_cd(d.search_tsv, websearch_to_tsquery(CAST(:cfg AS regconfig), :q)) AS rank
    FROM documents d
    JOIN domains dom ON dom.id = d.domain_id
    LEFT JOIN collections col ON col.id = d.collection_id
    WHERE d.is_duplicate_of_id IS NULL
      AND d.search_tsv @@ websearch_to_tsquery(CAST(:cfg AS regconfig), :q)
      AND (CAST(:domain AS text) IS NULL OR dom.host = :domain OR dom.host LIKE :domain_suffix)
      AND (CAST(:language AS text) IS NULL OR d.language = :language)
      AND (CAST(:doc_type AS text) IS NULL OR d.doc_type = :doc_type)
      AND (CAST(:file_type AS text) IS NULL OR d.file_type = :file_type)
      AND (CAST(:prog_lang AS text) IS NULL OR d.programming_lang = :prog_lang)
      AND (CAST(:collection_id AS integer) IS NULL OR d.collection_id = :collection_id)
      AND (CAST(:source_id AS integer) IS NULL OR d.source_id = :source_id)
      AND (
        NOT :enforce_tenant
        OR d.owner_id IS NULL
        OR d.owner_id = :owner_id
        OR (col.id IS NOT NULL AND col.is_public = true)
      )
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
        fts_language: str = "english",
    ) -> list[tuple[int, float]]:
        cleaned = query_text.strip()
        if not cleaned:
            return []
        cfg = fts_language.lower().strip()
        if cfg not in _ALLOWED_PG_CONFIGS:
            cfg = "english"
        domain = filters.domain.lower() if (filters and filters.domain) else None
        language = filters.language.lower() if (filters and filters.language) else None
        vertical = filters.vertical.lower() if (filters and filters.vertical) else "all"
        vertical_map = {
            "web": "web",
            "news": "news",
            "documents": "document",
            "docs": "docs",
            "code": "code",
            "images": "images",
        }
        doc_type = vertical_map.get(vertical) if vertical in vertical_map else None
        if doc_type in {"images", "code"}:
            # Images and code snippets can live on HTML web/docs pages too; post-filter handles them
            doc_type = None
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
                "cfg": cfg,
                "q": cleaned,
                "domain": domain,
                "domain_suffix": f"%.{domain}" if domain else None,
                "language": language,
                "doc_type": doc_type,
                "file_type": (filters.file_type.lower() if filters and filters.file_type else None),
                "prog_lang": (
                    filters.programming_lang.lower()
                    if filters and filters.programming_lang
                    else None
                ),
                "collection_id": filters.collection_id if filters else None,
                "source_id": filters.source_id if filters else None,
                "enforce_tenant": bool(filters.enforce_tenant) if filters else False,
                "owner_id": (filters.owner_id or "default") if filters else "default",
                "date_from": date_from,
                "date_to": date_to,
                "limit": min(max(limit, 1), 500),
            },
        )
        return [(int(row[0]), float(row[1])) for row in rows]
