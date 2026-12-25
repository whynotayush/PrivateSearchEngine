"""Add conditional crawl headers, PageRank link graph, and pagerank_weight setting.

Revision ID: 0002_v02_crawl_and_links
Revises: 0001_initial_schema
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_v02_crawl_and_links"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("etag", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("last_modified", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column(
                "pagerank_score",
                sa.Float(),
                nullable=False,
                server_default=sa.text("0.0"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "outgoing_links_json",
                sa.Text(),
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )

    op.create_table(
        "page_links",
        sa.Column("source_doc_id", sa.Integer(), nullable=False),
        sa.Column("target_doc_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["source_doc_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_doc_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_doc_id", "target_doc_id"),
    )
    op.create_index("ix_page_links_target_doc_id", "page_links", ["target_doc_id"])

    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "pagerank_weight",
                sa.Float(),
                nullable=False,
                server_default=sa.text("0.15"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("application_settings") as batch_op:
        batch_op.drop_column("pagerank_weight")

    op.drop_index("ix_page_links_target_doc_id", table_name="page_links")
    op.drop_table("page_links")

    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("outgoing_links_json")
        batch_op.drop_column("pagerank_score")
        batch_op.drop_column("last_modified")
        batch_op.drop_column("etag")
