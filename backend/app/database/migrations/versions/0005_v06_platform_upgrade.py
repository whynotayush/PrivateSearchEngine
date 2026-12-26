"""Add v0.6.0 platform tables, worker queue leases, tenant ownership, and verticals.

Revision ID: 0005_v06_platform_upgrade
Revises: 0004_v04_rbac_and_queue
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_v06_platform_upgrade"
down_revision: str | Sequence[str] | None = "0004_v04_rbac_and_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collections",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "owner_id", sa.String(length=64), nullable=False, server_default=sa.text("'default'")
        ),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retention_days", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_collections_owner_id", "collections", ["owner_id"])

    op.create_table(
        "content_sources",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("locator", sa.String(length=2048), nullable=False),
        sa.Column("collection_id", sa.Integer(), nullable=True),
        sa.Column(
            "allowed_domains_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("schedule_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("doc_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'idle'")),
        sa.Column(
            "owner_id", sa.String(length=64), nullable=False, server_default=sa.text("'default'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_content_sources_source_type", "content_sources", ["source_type"])
    op.create_index("ix_content_sources_collection_id", "content_sources", ["collection_id"])
    op.create_index("ix_content_sources_enabled", "content_sources", ["enabled"])
    op.create_index("ix_content_sources_owner_id", "content_sources", ["owner_id"])

    op.create_table(
        "saved_searches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("query_text", sa.String(length=512), nullable=False),
        sa.Column(
            "mode", sa.String(length=32), nullable=False, server_default=sa.text("'keyword'")
        ),
        sa.Column("filters_json", sa.Text(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("collection_id", sa.Integer(), nullable=True),
        sa.Column(
            "owner_id", sa.String(length=64), nullable=False, server_default=sa.text("'default'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_saved_searches_collection_id", "saved_searches", ["collection_id"])
    op.create_index("ix_saved_searches_owner_id", "saved_searches", ["owner_id"])

    op.create_table(
        "bookmarks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False, server_default=sa.text("''")),
        sa.Column("notes", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("collection_id", sa.Integer(), nullable=True),
        sa.Column(
            "owner_id", sa.String(length=64), nullable=False, server_default=sa.text("'default'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["collections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_bookmarks_document_id", "bookmarks", ["document_id"])
    op.create_index("ix_bookmarks_collection_id", "bookmarks", ["collection_id"])
    op.create_index("ix_bookmarks_owner_id", "bookmarks", ["owner_id"])

    op.create_table(
        "search_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("queries_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column(
            "owner_id", sa.String(length=64), nullable=False, server_default=sa.text("'default'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_sessions_owner_id", "search_sessions", ["owner_id"])

    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "queue_backend", sa.String(length=24), nullable=False, server_default=sa.text("'sql'")
        ),
        sa.Column("active_jobs", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=24), nullable=False, server_default=sa.text("'idle'")),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("worker_id"),
    )

    op.create_table(
        "backup_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "backend", sa.String(length=32), nullable=False, server_default=sa.text("'sqlite'")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("filename", name="uq_backup_records_filename"),
    )
    op.create_index("ix_backup_records_created_at", "backup_records", ["created_at"])

    with op.batch_alter_table("crawl_jobs") as batch_op:
        batch_op.add_column(
            sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("worker_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("collection_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_crawl_jobs_collection_id", ["collection_id"])
        batch_op.create_foreign_key(
            "fk_crawl_jobs_collection_id",
            "collections",
            ["collection_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column(
                "doc_type", sa.String(length=32), nullable=False, server_default=sa.text("'web'")
            )
        )
        batch_op.add_column(sa.Column("source_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("collection_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("file_type", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("programming_lang", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("publisher", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("owner_id", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_documents_doc_type", ["doc_type"])
        batch_op.create_index("ix_documents_source_id", ["source_id"])
        batch_op.create_index("ix_documents_collection_id", ["collection_id"])
        batch_op.create_index("ix_documents_file_type", ["file_type"])
        batch_op.create_index("ix_documents_programming_lang", ["programming_lang"])
        batch_op.create_index("ix_documents_owner_id", ["owner_id"])
        batch_op.create_foreign_key(
            "fk_documents_source_id",
            "content_sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_documents_collection_id",
            "collections",
            ["collection_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("search_queries") as batch_op:
        batch_op.add_column(
            sa.Column(
                "owner_id",
                sa.String(length=64),
                nullable=False,
                server_default=sa.text("'default'"),
            )
        )
        batch_op.create_index("ix_search_queries_owner_id", ["owner_id"])

    with op.batch_alter_table("search_history") as batch_op:
        batch_op.add_column(
            sa.Column(
                "owner_id",
                sa.String(length=64),
                nullable=False,
                server_default=sa.text("'default'"),
            )
        )
        batch_op.create_index("ix_search_history_owner_id", ["owner_id"])

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "store_search_history", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )
        batch_op.add_column(
            sa.Column(
                "offline_cache_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )

    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.add_column(
            sa.Column(
                "owner_id",
                sa.String(length=64),
                nullable=False,
                server_default=sa.text("'default'"),
            )
        )
        batch_op.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_api_keys_owner_id", ["owner_id"])

    with op.batch_alter_table("crawl_queue_items") as batch_op:
        batch_op.add_column(
            sa.Column(
                "domain_host", sa.String(length=255), nullable=False, server_default=sa.text("''")
            )
        )
        batch_op.add_column(
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
        batch_op.add_column(
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3"))
        )
        batch_op.add_column(sa.Column("available_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_crawl_queue_items_domain_host", ["domain_host"])
        batch_op.create_index("ix_crawl_queue_items_available_at", ["available_at"])


def downgrade() -> None:
    with op.batch_alter_table("crawl_queue_items") as batch_op:
        batch_op.drop_index("ix_crawl_queue_items_available_at")
        batch_op.drop_index("ix_crawl_queue_items_domain_host")
        batch_op.drop_column("heartbeat_at")
        batch_op.drop_column("available_at")
        batch_op.drop_column("max_attempts")
        batch_op.drop_column("attempts")
        batch_op.drop_column("domain_host")

    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.drop_index("ix_api_keys_owner_id")
        batch_op.drop_column("expires_at")
        batch_op.drop_column("owner_id")

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.drop_column("offline_cache_enabled")
        batch_op.drop_column("store_search_history")

    with op.batch_alter_table("search_history") as batch_op:
        batch_op.drop_index("ix_search_history_owner_id")
        batch_op.drop_column("owner_id")

    with op.batch_alter_table("search_queries") as batch_op:
        batch_op.drop_index("ix_search_queries_owner_id")
        batch_op.drop_column("owner_id")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("fk_documents_collection_id", type_="foreignkey")
        batch_op.drop_constraint("fk_documents_source_id", type_="foreignkey")
        batch_op.drop_index("ix_documents_owner_id")
        batch_op.drop_index("ix_documents_programming_lang")
        batch_op.drop_index("ix_documents_file_type")
        batch_op.drop_index("ix_documents_collection_id")
        batch_op.drop_index("ix_documents_source_id")
        batch_op.drop_index("ix_documents_doc_type")
        batch_op.drop_column("owner_id")
        batch_op.drop_column("publisher")
        batch_op.drop_column("programming_lang")
        batch_op.drop_column("file_type")
        batch_op.drop_column("collection_id")
        batch_op.drop_column("source_id")
        batch_op.drop_column("doc_type")

    with op.batch_alter_table("crawl_jobs") as batch_op:
        batch_op.drop_constraint("fk_crawl_jobs_collection_id", type_="foreignkey")
        batch_op.drop_index("ix_crawl_jobs_collection_id")
        batch_op.drop_column("collection_id")
        batch_op.drop_column("heartbeat_at")
        batch_op.drop_column("worker_id")
        batch_op.drop_column("paused")

    op.drop_index("ix_backup_records_created_at", table_name="backup_records")
    op.drop_table("backup_records")
    op.drop_table("worker_heartbeats")
    op.drop_index("ix_search_sessions_owner_id", table_name="search_sessions")
    op.drop_table("search_sessions")
    op.drop_index("ix_bookmarks_owner_id", table_name="bookmarks")
    op.drop_index("ix_bookmarks_collection_id", table_name="bookmarks")
    op.drop_index("ix_bookmarks_document_id", table_name="bookmarks")
    op.drop_table("bookmarks")
    op.drop_index("ix_saved_searches_owner_id", table_name="saved_searches")
    op.drop_index("ix_saved_searches_collection_id", table_name="saved_searches")
    op.drop_table("saved_searches")
    op.drop_index("ix_content_sources_owner_id", table_name="content_sources")
    op.drop_index("ix_content_sources_enabled", table_name="content_sources")
    op.drop_index("ix_content_sources_collection_id", table_name="content_sources")
    op.drop_index("ix_content_sources_source_type", table_name="content_sources")
    op.drop_table("content_sources")
    op.drop_index("ix_collections_owner_id", table_name="collections")
    op.drop_table("collections")
