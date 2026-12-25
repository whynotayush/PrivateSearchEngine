"""Add anchor text, reranker settings, and immutable admin audit logs.

Revision ID: 0003_v03_anchor_rerank_audit
Revises: 0002_v02_crawl_and_links
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_v03_anchor_rerank_audit"
down_revision: str | Sequence[str] | None = "0002_v02_crawl_and_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column(
                "outgoing_link_anchors_json",
                sa.Text(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )

    with op.batch_alter_table("page_links") as batch_op:
        batch_op.add_column(
            sa.Column(
                "anchor_text",
                sa.Text(),
                nullable=False,
                server_default=sa.text("''"),
            )
        )

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "anchor_weight",
                sa.Float(),
                nullable=False,
                server_default=sa.text("0.25"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "reranker_mode",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'none'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "reranker_top_k",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("20"),
            )
        )

    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=255), nullable=False),
        sa.Column("actor_fingerprint", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_admin_audit_logs_action", "admin_audit_logs", ["action"])
    op.create_index("ix_admin_audit_logs_created_at", "admin_audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_admin_audit_logs_created_at", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_action", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.drop_column("reranker_top_k")
        batch_op.drop_column("reranker_mode")
        batch_op.drop_column("anchor_weight")

    with op.batch_alter_table("page_links") as batch_op:
        batch_op.drop_column("anchor_text")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("outgoing_link_anchors_json")
