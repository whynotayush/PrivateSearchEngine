"""v0.7.0 schema: scheduler leases, structured entities/images/code, federated peers, backup metadata.

Revision ID: 0006_v07_platform_max
Revises: 0005_v06_platform_upgrade
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_v07_platform_max"
down_revision: str | Sequence[str] | None = "0005_v06_platform_upgrade"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "federated_peers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("base_url", sa.String(length=1024), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "signing_alg",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'hmac-sha256'"),
        ),
        sa.Column("secret_env_var", sa.String(length=128), nullable=True),
        sa.Column("public_key_pem", sa.Text(), nullable=True),
        sa.Column("public_key_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("timeout_ms", sa.Integer(), nullable=False, server_default=sa.text("2500")),
        sa.Column(
            "trust_tier", sa.String(length=24), nullable=False, server_default=sa.text("'peer'")
        ),
        sa.Column("last_ping_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_ping_ok", sa.Boolean(), nullable=True),
        sa.Column("last_latency_ms", sa.Float(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("base_url", name="uq_federated_peers_base_url"),
    )
    op.create_index("ix_federated_peers_enabled", "federated_peers", ["enabled"])

    with op.batch_alter_table("crawl_jobs") as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("owner_id", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_crawl_jobs_source_id", ["source_id"])
        batch_op.create_index("ix_crawl_jobs_owner_id", ["owner_id"])
        batch_op.create_foreign_key(
            "fk_crawl_jobs_source_id",
            "content_sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column("entities_json", sa.Text(), nullable=False, server_default=sa.text("'[]'"))
        )
        batch_op.add_column(
            sa.Column("images_json", sa.Text(), nullable=False, server_default=sa.text("'[]'"))
        )
        batch_op.add_column(
            sa.Column(
                "code_symbols_json", sa.Text(), nullable=False, server_default=sa.text("'[]'")
            )
        )

    with op.batch_alter_table("content_sources") as batch_op:
        batch_op.add_column(sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("lease_owner", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "consecutive_failures", sa.Integer(), nullable=False, server_default=sa.text("0")
            )
        )
        batch_op.add_column(sa.Column("backoff_until", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("etag", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("last_modified", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("last_job_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_content_sources_next_run_at", ["next_run_at"])

    with op.batch_alter_table("backup_records") as batch_op:
        batch_op.alter_column(
            "size_bytes",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=False,
        )
        batch_op.add_column(
            sa.Column(
                "target_type",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'local'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "target_uri", sa.String(length=1024), nullable=False, server_default=sa.text("''")
            )
        )
        batch_op.add_column(sa.Column("pg_format", sa.String(length=32), nullable=True))

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.add_column(
            sa.Column("federation_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column("clustering_enabled", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column("prf_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column(
                "allow_external_image_previews",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column("otel_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )

    with op.batch_alter_table("crawl_queue_items") as batch_op:
        batch_op.create_index(
            "ix_crawl_queue_items_status_avail_id", ["status", "available_at", "id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("crawl_queue_items") as batch_op:
        batch_op.drop_index("ix_crawl_queue_items_status_avail_id")

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.drop_column("otel_enabled")
        batch_op.drop_column("allow_external_image_previews")
        batch_op.drop_column("prf_enabled")
        batch_op.drop_column("clustering_enabled")
        batch_op.drop_column("federation_enabled")

    with op.batch_alter_table("backup_records") as batch_op:
        batch_op.drop_column("pg_format")
        batch_op.drop_column("target_uri")
        batch_op.drop_column("target_type")
        batch_op.alter_column(
            "size_bytes",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=False,
        )

    with op.batch_alter_table("content_sources") as batch_op:
        batch_op.drop_index("ix_content_sources_next_run_at")
        batch_op.drop_column("last_job_id")
        batch_op.drop_column("last_modified")
        batch_op.drop_column("etag")
        batch_op.drop_column("backoff_until")
        batch_op.drop_column("consecutive_failures")
        batch_op.drop_column("lease_expires_at")
        batch_op.drop_column("lease_owner")
        batch_op.drop_column("next_run_at")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("code_symbols_json")
        batch_op.drop_column("images_json")
        batch_op.drop_column("entities_json")

    with op.batch_alter_table("crawl_jobs") as batch_op:
        batch_op.drop_constraint("fk_crawl_jobs_source_id", type_="foreignkey")
        batch_op.drop_index("ix_crawl_jobs_owner_id")
        batch_op.drop_index("ix_crawl_jobs_source_id")
        batch_op.drop_column("owner_id")
        batch_op.drop_column("source_id")

    op.drop_index("ix_federated_peers_enabled", table_name="federated_peers")
    op.drop_table("federated_peers")
