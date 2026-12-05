from __future__ import annotations

from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.repository import DeliveryRepository
from modules.delivery.domain.value_objects import (
    Address,
    AssignmentMode,
    CourierAssignment,
    CourierId,
    DeliveryId,
    DeliveryItem,
    DeliveryStatus,
    OrderId,
    Recipient,
)
from modules.delivery.infrastructure.models import DeliveryModel

_ACTIVE_STATUSES = (
    DeliveryStatus.ASSIGNED.value,
    DeliveryStatus.PICKED_UP.value,
)


class SQLAlchemyDeliveryRepository(DeliveryRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, delivery: Delivery) -> None:
        self._session.add(_to_model(delivery))

    async def update(self, delivery: Delivery) -> None:
        stmt = select(DeliveryModel).where(DeliveryModel.id == delivery.id.value)
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            self._session.add(_to_model(delivery))
            return

        existing.courier_id = (
            delivery.courier_id.value if delivery.courier_id is not None else None
        )
        existing.status = delivery.status.value
        existing.assignment_mode = (
            delivery.assignment.mode.value
            if delivery.assignment is not None
            else None
        )
        existing.assigned_by = (
            delivery.assignment.assigned_by
            if delivery.assignment is not None
            else None
        )
        existing.assigned_at = delivery.assigned_at
        existing.picked_up_at = delivery.picked_up_at
        existing.delivered_at = delivery.delivered_at
        existing.version = delivery.version

    async def get(self, id: DeliveryId) -> Delivery | None:
        stmt = select(DeliveryModel).where(DeliveryModel.id == id.value)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_for_update(self, id: DeliveryId) -> Delivery | None:
        stmt = (
            select(DeliveryModel)
            .where(DeliveryModel.id == id.value)
            .with_for_update()
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_by_order_id(self, order_id: OrderId) -> Delivery | None:
        stmt = select(DeliveryModel).where(DeliveryModel.order_id == order_id.value)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        courier_id: CourierId | None = None,
        status: DeliveryStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Delivery], int]:
        filters: list[ColumnElement[bool]] = []
        if courier_id is not None:
            filters.append(DeliveryModel.courier_id == courier_id.value)
        if status is not None:
            filters.append(DeliveryModel.status == status.value)
        if tenant_id is not None:
            filters.append(
                or_(
                    DeliveryModel.tenant_id == tenant_id,
                    DeliveryModel.tenant_id.is_(None),
                )
            )

        total = (
            await self._session.execute(
                select(func.count()).select_from(DeliveryModel).where(*filters)
            )
        ).scalar_one()

        stmt = (
            select(DeliveryModel)
            .where(*filters)
            .order_by(DeliveryModel.created_at.desc(), DeliveryModel.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows], int(total)

    async def count_active_by_courier(
        self, tenant_id: str | None = None
    ) -> dict[UUID, int]:
        filters: list[ColumnElement[bool]] = [
            DeliveryModel.status.in_(_ACTIVE_STATUSES),
            DeliveryModel.courier_id.is_not(None),
        ]
        if tenant_id is not None:
            filters.append(
                or_(
                    DeliveryModel.tenant_id == tenant_id,
                    DeliveryModel.tenant_id.is_(None),
                )
            )

        stmt = (
            select(DeliveryModel.courier_id, func.count())
            .where(*filters)
            .group_by(DeliveryModel.courier_id)
        )
        rows = (await self._session.execute(stmt)).all()
        return {
            courier_id: int(count)
            for courier_id, count in rows
            if courier_id is not None
        }

    async def list_pending_assignment(self, limit: int) -> list[Delivery]:
        stmt = (
            select(DeliveryModel)
            .where(DeliveryModel.status == DeliveryStatus.PENDING_ASSIGNMENT.value)
            .order_by(DeliveryModel.created_at, DeliveryModel.id)
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows]


def _to_model(delivery: Delivery) -> DeliveryModel:
    return DeliveryModel(
        id=delivery.id.value,
        order_id=delivery.order_id.value,
        tenant_id=delivery.tenant_id,
        courier_id=(
            delivery.courier_id.value if delivery.courier_id is not None else None
        ),
        status=delivery.status.value,
        address=delivery.address.to_dict(),
        recipient=delivery.recipient.to_dict(),
        items=[item.to_dict() for item in delivery.items],
        assignment_mode=(
            delivery.assignment.mode.value
            if delivery.assignment is not None
            else None
        ),
        assigned_by=(
            delivery.assignment.assigned_by
            if delivery.assignment is not None
            else None
        ),
        created_at=delivery.created_at,
        assigned_at=delivery.assigned_at,
        picked_up_at=delivery.picked_up_at,
        delivered_at=delivery.delivered_at,
        version=delivery.version,
    )


def _to_domain(model: DeliveryModel) -> Delivery:
    assignment = None
    if (
        model.courier_id is not None
        and model.assignment_mode is not None
        and model.assigned_at is not None
    ):
        assignment = CourierAssignment(
            courier_id=CourierId(model.courier_id),
            assigned_at=model.assigned_at,
            mode=AssignmentMode(model.assignment_mode),
            assigned_by=model.assigned_by,
        )

    return Delivery(
        id=DeliveryId(model.id),
        order_id=OrderId(model.order_id),
        courier_id=CourierId(model.courier_id) if model.courier_id else None,
        status=DeliveryStatus(model.status),
        address=Address.from_dict(model.address),
        recipient=Recipient.from_dict(model.recipient),
        items=[DeliveryItem.from_dict(item) for item in model.items],
        assignment=assignment,
        created_at=model.created_at,
        assigned_at=model.assigned_at,
        picked_up_at=model.picked_up_at,
        delivered_at=model.delivered_at,
        tenant_id=model.tenant_id,
        version=model.version,
    )
