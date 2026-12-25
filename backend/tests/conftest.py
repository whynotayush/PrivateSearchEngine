"""Shared pytest fixtures ensuring test isolation."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# Prevent default app import from touching disk
os.environ.setdefault("PSE_DATABASE_URL", "sqlite:///:memory:")

from app.config import Settings
from app.database.session import DatabaseManager


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Return isolated Settings pointing to a per-test SQLite file."""
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test_search.db'}",
        admin_api_key="test-admin-secret-token",
        crawler_default_delay_seconds=0.0,
        crawler_allow_loopback_in_tests=False,
        embeddings_enabled=False,
        embedding_provider="none",
        rate_limit_search_per_minute=500,
        rate_limit_admin_per_minute=200,
    )


@pytest.fixture()
def db_manager(test_settings: Settings) -> Iterator[DatabaseManager]:
    """Provide an initialized DatabaseManager with schema created and disposed after test."""
    manager = DatabaseManager(test_settings)
    manager.create_schema()
    try:
        yield manager
    finally:
        manager.dispose()
