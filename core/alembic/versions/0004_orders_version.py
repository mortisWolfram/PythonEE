"""orders: optimistic concurrency version

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    # Approximate backfill: every order that moved past creation gets version 2.
    # A historical multi-seller order that was shipped more than once would
    # really be at version 3+, but transition history is not persisted here.
    # An exact recomputation (from outbox/events) is out of scope for now.
    op.execute(
        "UPDATE orders SET version = 2 "
        "WHERE status IN ('partially_shipped', 'shipped')"
    )


def downgrade() -> None:
    op.drop_column("orders", "version")
