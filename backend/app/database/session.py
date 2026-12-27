"""Database engine, SQLite PRAGMA configuration, FTS5 bootstrap, and session management."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.database.models import Base
from app.database.postgres_schema import detect_db_dialect

FTS5_TABLE_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_id UNINDEXED,
    title,
    headings_text,
    meta_description,
    main_text,
    domain_host,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""
FTS5_VOCAB_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts_vocab USING fts5vocab(documents_fts, row);"
)


def _configure_sqlite_connection(dbapi_connection: Any, is_memory: bool) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")
    cursor.execute("PRAGMA busy_timeout = 5000;")
    cursor.execute("PRAGMA temp_store = MEMORY;")
    if not is_memory:
        cursor.execute("PRAGMA journal_mode = WAL;")
        cursor.execute("PRAGMA synchronous = NORMAL;")
    cursor.close()


def create_db_engine(database_url: str, *, pool_size: int = 10, max_overflow: int = 20) -> Engine:
    """Create SQLAlchemy engine tuned for SQLite WAL or PostgreSQL pooling."""
    dialect = detect_db_dialect(database_url)
    is_sqlite = dialect == "sqlite"
    is_memory = ":memory:" in database_url

    if is_sqlite and not is_memory:
        prefix = "sqlite:///"
        if database_url.startswith(prefix):
            db_path = Path(database_url[len(prefix) :])
            db_path.parent.mkdir(parents=True, exist_ok=True)

    connect_args = {"check_same_thread": False} if is_sqlite else {}
    pool_kwargs: dict[str, Any] = {}
    if is_sqlite and is_memory:
        pool_kwargs = {"poolclass": StaticPool}
    elif dialect == "postgresql":
        pool_kwargs = {"pool_size": pool_size, "max_overflow": max_overflow}
    engine = create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
        pool_pre_ping=True,
        **pool_kwargs,
    )

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _on_connect(dbapi_conn: Any, _connection_record: Any) -> None:
            _configure_sqlite_connection(dbapi_conn, is_memory=is_memory)

    return engine


def ensure_fts5_table(engine: Engine) -> None:
    """Create the FTS5 virtual table and unstemmed vocabulary view on SQLite engines."""
    if detect_db_dialect(str(engine.url)) != "sqlite":
        return
    with engine.begin() as conn:
        conn.execute(text(FTS5_TABLE_DDL))
        conn.execute(text(FTS5_VOCAB_DDL))


def init_database(engine: Engine) -> None:
    """Initialize relational tables and FTS5 index schema (used in tests/bootstrap)."""
    Base.metadata.create_all(bind=engine)
    ensure_fts5_table(engine)


class DatabaseManager:
    """Encapsulates SQLAlchemy Engine and SessionLocal lifecycle."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.engine = create_db_engine(
            self.settings.database_url,
            pool_size=self.settings.db_pool_size,
            max_overflow=self.settings.db_max_overflow,
        )
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    def create_schema(self) -> None:
        """Create schema tables and FTS5 virtual table."""
        init_database(self.engine)

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        """Yield a transactional SQLAlchemy session."""
        db = self.session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def dispose(self) -> None:
        """Dispose connection pool resources cleanly."""
        self.engine.dispose()
