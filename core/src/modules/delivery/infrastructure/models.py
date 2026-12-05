from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared.persistence.base import Base

# ``JSONB`` on Postgres, plain ``JSON`` elsewhere. The migration always
# creates a real ``JSONB`` column.
_JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class OrderDeliverySnapshotModel(Base):
    """Projection of an order, needed to build a delivery without calling orders."""

    __tablename__ = "order_delivery_snapshots"

    order_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    address: Mapped[dict[str, Any] | None] = mapped_column(
        _JSON_TYPE, nullable=True
    )
    recipient: Mapped[dict[str, Any] | None] = mapped_column(
        _JSON_TYPE, nullable=True
    )
    items: Mapped[list[dict[str, Any]] | None] = mapped_column(
        _JSON_TYPE, nullable=True
    )
    order_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
    )


class DeliveryModel(Base):
    __tablename__ = "deliveries"
    __table_args__ = (
        Index("ix_deliveries_status_created_at", "status", "created_at"),
        Index("ix_deliveries_courier_id_status", "courier_id", "status"),
        CheckConstraint(
            "status IN ('pending_assignment', 'assigned', 'picked_up', "
            "'delivered', 'failed')",
            name="ck_deliveries_status",
        ),
        CheckConstraint(
            "assignment_mode IN ('auto', 'manual')",
            name="ck_deliveries_assignment_mode",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    order_id: Mapped[UUID] = mapped_column(nullable=False, unique=True)
    tenant_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    courier_id: Mapped[UUID | None] = mapped_column(nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    address: Mapped[dict[str, Any]] = mapped_column(_JSON_TYPE, nullable=False)
    recipient: Mapped[dict[str, Any]] = mapped_column(_JSON_TYPE, nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(_JSON_TYPE, nullable=False)
    assignment_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    assigned_by: Mapped[UUID | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    picked_up_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
