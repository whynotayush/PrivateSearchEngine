"""Explicit PostgreSQL extension & search index initializer (run once after Alembic)."""

from __future__ import annotations

import logging

from app.config import get_settings
from app.database.backends import PostgresFullTextBackend
from app.database.postgres_schema import detect_db_dialect
from app.database.session import DatabaseManager

logger = logging.getLogger(__name__)


def main() -> None:
    settings = get_settings()
    if detect_db_dialect(settings.database_url) != "postgresql":
        logger.info("Skipping PostgreSQL initializer for non-PostgreSQL database URL.")
        return
    db = DatabaseManager(settings)
    backend = PostgresFullTextBackend()
    with db.session() as session:
        backend.ensure_extensions(session, embedding_dimensions=384)
    db.dispose()
    logger.info("PostgreSQL tsvector GIN and pgvector HNSW DDL applied cleanly.")


if __name__ == "__main__":
    main()
