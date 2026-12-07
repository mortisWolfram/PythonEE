"""delivery: order_delivery_snapshots, deliveries, orders.delivered_at

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DELIVERY_STATUSES = (
    "pending_assignment",
    "assigned",
    "picked_up",
    "delivered",
    "failed",
)
_ASSIGNMENT_MODES = ("auto", "manual")


def upgrade() -> None:
    # ---- orders: delivery completion timestamp -----------------------------
    op.add_column(
        "orders",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )

    # ---- order_delivery_snapshots (delivery projection of order-placed) ----
    op.create_table(
        "order_delivery_snapshots",
        sa.Column("order_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(255), nullable=True),
        sa.Column("address", postgresql.JSONB(), nullable=True),
        sa.Column("recipient", postgresql.JSONB(), nullable=True),
        sa.Column("items", postgresql.JSONB(), nullable=True),
        sa.Column("order_status", sa.String(32), nullable=True),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_order_delivery_snapshots_tenant_id",
        "order_delivery_snapshots",
        ["tenant_id"],
    )

    # ---- deliveries (ADR-0008: no cross-module FK to orders) ---------------
    op.create_table(
        "deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("tenant_id", sa.String(255), nullable=True),
        sa.Column("courier_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("address", postgresql.JSONB(), nullable=False),
        sa.Column("recipient", postgresql.JSONB(), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("assignment_mode", sa.String(16), nullable=True),
        sa.Column("assigned_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("picked_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.CheckConstraint(
            "status IN ("
            + ", ".join(f"'{status}'" for status in _DELIVERY_STATUSES)
            + ")",
            name="ck_deliveries_status",
        ),
        sa.CheckConstraint(
            "assignment_mode IN ("
            + ", ".join(f"'{mode}'" for mode in _ASSIGNMENT_MODES)
            + ")",
            name="ck_deliveries_assignment_mode",
        ),
    )
    op.create_index("ix_deliveries_courier_id", "deliveries", ["courier_id"])
    op.create_index("ix_deliveries_tenant_id", "deliveries", ["tenant_id"])
    op.create_index(
        "ix_deliveries_status_created_at", "deliveries", ["status", "created_at"]
    )
    op.create_index(
        "ix_deliveries_courier_id_status", "deliveries", ["courier_id", "status"]
    )

    # ---- backfill: every already shipped order gets one delivery -----------
    op.execute(
        """
        INSERT INTO deliveries (
            id, order_id, tenant_id, courier_id, status,
            address, recipient, items,
            assignment_mode, assigned_by, created_at, version
        )
        SELECT
            gen_random_uuid(),
            o.id,
            o.tenant_id,
            NULL,
            'pending_assignment',
            o.delivery_address,
            o.recipient,
            COALESCE(
                (
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'productId', i.product_id,
                            'name', i.name,
                            'quantity', i.quantity
                        )
                        ORDER BY i.id
                    )
                    FROM order_items i
                    WHERE i.order_id = o.id
                ),
                '[]'::jsonb
            ),
            NULL,
            NULL,
            now(),
            1
        FROM orders o
        WHERE o.status = 'shipped'
          AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.id)
          AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.order_id = o.id)
        """
    )


def downgrade() -> None:
    op.drop_table("deliveries")
    op.drop_table("order_delivery_snapshots")
    op.drop_column("orders", "delivered_at")
