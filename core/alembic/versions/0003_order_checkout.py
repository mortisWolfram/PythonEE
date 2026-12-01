"""order checkout: delivery address, recipient, item name snapshot, totals

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SENTINEL_ADDRESS = (
    '{"country": "XX", "city": "unknown", "street": "unknown", '
    '"building": "unknown", "postalCode": "000000"}'
)
_SENTINEL_RECIPIENT = '{"name": "unknown", "phone": "+70000000000"}'


def upgrade() -> None:
    # ---- orders: delivery snapshot + server-computed total -----------------
    op.add_column(
        "orders",
        sa.Column("delivery_address", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "orders",
        sa.Column("recipient", postgresql.JSONB(), nullable=True),
    )
    op.add_column("orders", sa.Column("comment", sa.String(1000), nullable=True))
    op.add_column("orders", sa.Column("total_amount", sa.Numeric(18, 2), nullable=True))
    op.add_column("orders", sa.Column("total_currency", sa.String(3), nullable=True))

    # Rows created before checkout existed get a schema-valid sentinel.
    op.execute(
        f"UPDATE orders SET delivery_address = '{_SENTINEL_ADDRESS}'::jsonb "
        "WHERE delivery_address IS NULL"
    )
    op.execute(
        f"UPDATE orders SET recipient = '{_SENTINEL_RECIPIENT}'::jsonb "
        "WHERE recipient IS NULL"
    )
    op.execute(
        """
        UPDATE orders
        SET total_amount = COALESCE(
                (
                    SELECT SUM(oi.unit_price_amount * oi.quantity)
                    FROM order_items oi
                    WHERE oi.order_id = orders.id
                ),
                0
            ),
            total_currency = 'RUB'
        WHERE total_amount IS NULL OR total_currency IS NULL
        """
    )

    op.alter_column("orders", "delivery_address", nullable=False)
    op.alter_column("orders", "recipient", nullable=False)
    op.alter_column("orders", "total_amount", nullable=False)
    op.alter_column("orders", "total_currency", nullable=False)

    # ---- order_items: product name snapshot --------------------------------
    op.add_column("order_items", sa.Column("name", sa.String(255), nullable=True))
    op.execute("UPDATE order_items SET name = 'unknown' WHERE name IS NULL")
    op.alter_column("order_items", "name", nullable=False)


def downgrade() -> None:
    op.drop_column("order_items", "name")
    op.drop_column("orders", "total_currency")
    op.drop_column("orders", "total_amount")
    op.drop_column("orders", "comment")
    op.drop_column("orders", "recipient")
    op.drop_column("orders", "delivery_address")
