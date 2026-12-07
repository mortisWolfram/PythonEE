from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from modules.delivery.domain.entities import OrderDeliverySnapshot
from modules.delivery.domain.repository import DeliveryProjectionRepository
from modules.delivery.domain.value_objects import (
    Address,
    DeliveryItem,
    OrderId,
    Recipient,
)
from modules.delivery.infrastructure.models import OrderDeliverySnapshotModel


class SQLAlchemyDeliveryProjectionRepository(DeliveryProjectionRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_for_update(
        self, order_id: OrderId
    ) -> OrderDeliverySnapshot | None:
        stmt = (
            select(OrderDeliverySnapshotModel)
            .where(OrderDeliverySnapshotModel.order_id == order_id.value)
            .with_for_update()
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_snapshot(row) if row is not None else None

    async def upsert(self, projection: OrderDeliverySnapshot) -> None:
        updated_at = projection.updated_at or datetime.now(UTC)
        stmt = pg_insert(OrderDeliverySnapshotModel).values(
            order_id=projection.order_id.value,
            tenant_id=projection.tenant_id,
            address=(
                projection.address.to_dict()
                if projection.address is not None
                else None
            ),
            recipient=(
                projection.recipient.to_dict()
                if projection.recipient is not None
                else None
            ),
            items=(
                [item.to_dict() for item in projection.items]
                if projection.items is not None
                else None
            ),
            order_status=projection.order_status,
            shipped_at=projection.shipped_at,
            updated_at=updated_at,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["order_id"],
            set_={
                # COALESCE: an out-of-order event with a missing field must
                # not erase what a previous event already stored.
                "tenant_id": func.coalesce(
                    excluded.tenant_id, OrderDeliverySnapshotModel.tenant_id
                ),
                "address": func.coalesce(
                    excluded.address, OrderDeliverySnapshotModel.address
                ),
                "recipient": func.coalesce(
                    excluded.recipient, OrderDeliverySnapshotModel.recipient
                ),
                # ``excluded.items`` would resolve to ``ColumnCollection.items``
                # (a bound method), so the column must be indexed explicitly.
                "items": func.coalesce(
                    excluded["items"],
                    OrderDeliverySnapshotModel.__table__.c["items"],
                ),
                "order_status": func.coalesce(
                    excluded.order_status, OrderDeliverySnapshotModel.order_status
                ),
                "shipped_at": func.coalesce(
                    excluded.shipped_at, OrderDeliverySnapshotModel.shipped_at
                ),
                "updated_at": excluded.updated_at,
            },
        )
        await self._session.execute(stmt)


def _to_snapshot(model: OrderDeliverySnapshotModel) -> OrderDeliverySnapshot:
    return OrderDeliverySnapshot(
        order_id=OrderId(model.order_id),
        tenant_id=model.tenant_id,
        address=(
            Address.from_dict(model.address) if model.address is not None else None
        ),
        recipient=(
            Recipient.from_dict(model.recipient)
            if model.recipient is not None
            else None
        ),
        items=(
            [DeliveryItem.from_dict(item) for item in model.items]
            if model.items is not None
            else None
        ),
        order_status=model.order_status,
        shipped_at=model.shipped_at,
        updated_at=model.updated_at,
    )
