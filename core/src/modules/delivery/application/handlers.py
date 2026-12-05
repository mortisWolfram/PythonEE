from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import structlog

from modules.delivery.application.commands import (
    AssignCourier,
    MarkDelivered,
    ProjectOrderPlaced,
    ProjectOrderShipped,
)
from modules.delivery.application.outbox import to_outbox
from modules.delivery.application.ports import CourierDirectory
from modules.delivery.application.unit_of_work import DeliveryUnitOfWork
from modules.delivery.domain.entities import Delivery, OrderDeliverySnapshot
from modules.delivery.domain.exceptions import (
    AccessDeniedError,
    DeliveryNotCompletableError,
    DeliveryNotFoundError,
)
from modules.delivery.domain.services import select_courier
from modules.delivery.domain.value_objects import (
    AssignmentMode,
    CourierId,
    DeliveryId,
    DeliveryStatus,
    OrderId,
)
from shared.application.command_handler import CommandHandler

log = structlog.get_logger(__name__)


class AssignCourierHandler(CommandHandler[AssignCourier]):
    """Assign a courier to a pending delivery (auto or manual)."""

    def __init__(
        self,
        uow_factory: Callable[[], DeliveryUnitOfWork],
        directory: CourierDirectory,
    ) -> None:
        self._uow_factory = uow_factory
        self._directory = directory

    async def handle(self, command: AssignCourier) -> None:
        now = datetime.now(UTC)

        async with self._uow_factory() as uow:
            delivery = await uow.deliveries.get_for_update(
                DeliveryId(command.delivery_id)
            )
            if delivery is None:
                log.info(
                    "delivery_assign_skipped_unknown",
                    delivery_id=str(command.delivery_id),
                    message_id=str(command.message_id),
                )
                return
            if delivery.status is not DeliveryStatus.PENDING_ASSIGNMENT:
                log.info(
                    "delivery_assign_skipped_status",
                    delivery_id=str(command.delivery_id),
                    status=delivery.status.value,
                )
                return

            if command.courier_id is not None:
                courier = await self._directory.get_active(
                    command.courier_id, command.tenant_id
                )
                mode = AssignmentMode.MANUAL
                assigned_by = command.actor_id
            else:
                candidates = await self._directory.list_active(command.tenant_id)
                active_counts = await uow.deliveries.count_active_by_courier(
                    command.tenant_id
                )
                courier = select_courier(candidates, active_counts)
                mode = AssignmentMode.AUTO
                assigned_by = None

            if courier is None:
                log.info(
                    "delivery_assign_no_courier",
                    delivery_id=str(command.delivery_id),
                    manual=mode is AssignmentMode.MANUAL,
                    tenant_id=command.tenant_id,
                )
                return

            delivery.assign(
                courier_id=CourierId(courier.id),
                mode=mode,
                assigned_by=assigned_by,
                now=now,
            )
            await uow.deliveries.update(delivery)
            for event in delivery.pull_events():
                await uow.outbox.add(
                    to_outbox(
                        event,
                        aggregate_id=str(delivery.id.value),
                        correlation_id=command.correlation_id,
                        causation_id=command.message_id,
                        tenant_id=command.tenant_id,
                    )
                )
            await uow.commit()

        log.info(
            "delivery_assigned",
            delivery_id=str(command.delivery_id),
            courier_id=str(courier.id),
            mode=mode.value,
            message_id=str(command.message_id),
            correlation_id=str(command.correlation_id),
        )


class MarkDeliveredHandler(CommandHandler[MarkDelivered]):
    """Complete a delivery on the courier's command."""

    def __init__(self, uow_factory: Callable[[], DeliveryUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, command: MarkDelivered) -> None:
        now = datetime.now(UTC)

        async with self._uow_factory() as uow:
            delivery = await uow.deliveries.get_for_update(
                DeliveryId(command.delivery_id)
            )
            if delivery is None:
                raise DeliveryNotFoundError(str(command.delivery_id))

            if delivery.courier_id != CourierId(command.courier_id):
                raise AccessDeniedError(
                    "delivery is assigned to another courier"
                )

            if delivery.status is DeliveryStatus.DELIVERED:
                log.info(
                    "delivery_mark_delivered_already_done",
                    delivery_id=str(command.delivery_id),
                    message_id=str(command.message_id),
                )
                return

            if delivery.status not in (
                DeliveryStatus.ASSIGNED,
                DeliveryStatus.PICKED_UP,
            ):
                raise DeliveryNotCompletableError(
                    f"cannot complete a delivery in status {delivery.status.value!r}"
                )

            if not delivery.complete(now):
                return

            await uow.deliveries.update(delivery)
            for event in delivery.pull_events():
                await uow.outbox.add(
                    to_outbox(
                        event,
                        aggregate_id=str(delivery.id.value),
                        correlation_id=command.correlation_id,
                        causation_id=command.message_id,
                        tenant_id=command.tenant_id,
                    )
                )
            await uow.commit()

        log.info(
            "delivery_completed",
            delivery_id=str(command.delivery_id),
            courier_id=str(command.courier_id),
            message_id=str(command.message_id),
            correlation_id=str(command.correlation_id),
        )


class OrderPlacedProjectionHandler:
    """Upsert the order snapshot from ``order-placed`` and create a delivery if ready."""

    def __init__(self, uow_factory: Callable[[], DeliveryUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, command: ProjectOrderPlaced) -> UUID | None:
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            snapshot = await uow.projections.get_for_update(
                OrderId(command.order_id)
            )
            merged = _merge_placed(snapshot, command)
            await uow.projections.upsert(merged)
            created = await _create_delivery_if_ready(uow, merged, now)
            await uow.commit()

        if created is not None:
            log.info(
                "delivery_created_from_order_placed",
                delivery_id=str(created),
                order_id=str(command.order_id),
            )
        return created


class OrderShippedProjectionHandler:
    """Upsert the order status from ``order-shipped`` and create a delivery if ready."""

    def __init__(self, uow_factory: Callable[[], DeliveryUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, command: ProjectOrderShipped) -> UUID | None:
        now = datetime.now(UTC)
        async with self._uow_factory() as uow:
            snapshot = await uow.projections.get_for_update(
                OrderId(command.order_id)
            )
            merged = _merge_shipped(snapshot, command)
            await uow.projections.upsert(merged)
            created = await _create_delivery_if_ready(uow, merged, now)
            await uow.commit()

        if created is not None:
            log.info(
                "delivery_created_from_order_shipped",
                delivery_id=str(created),
                order_id=str(command.order_id),
            )
        return created


def _merge_placed(
    existing: OrderDeliverySnapshot | None,
    command: ProjectOrderPlaced,
) -> OrderDeliverySnapshot:
    if existing is None:
        return OrderDeliverySnapshot(
            order_id=OrderId(command.order_id),
            tenant_id=command.tenant_id,
            address=command.address,
            recipient=command.recipient,
            items=list(command.items),
        )
    if existing.tenant_id is None:
        existing.tenant_id = command.tenant_id
    existing.address = command.address
    existing.recipient = command.recipient
    existing.items = list(command.items)
    existing.updated_at = datetime.now(UTC)
    return existing


def _merge_shipped(
    existing: OrderDeliverySnapshot | None,
    command: ProjectOrderShipped,
) -> OrderDeliverySnapshot:
    snapshot = existing or OrderDeliverySnapshot(
        order_id=OrderId(command.order_id),
        tenant_id=command.tenant_id,
    )
    if snapshot.tenant_id is None:
        snapshot.tenant_id = command.tenant_id
    snapshot.order_status = command.order_status
    snapshot.shipped_at = command.shipped_at
    snapshot.updated_at = datetime.now(UTC)
    return snapshot


async def _create_delivery_if_ready(
    uow: DeliveryUnitOfWork,
    snapshot: OrderDeliverySnapshot,
    now: datetime,
) -> UUID | None:
    if snapshot.order_status != "shipped" or not snapshot.is_complete:
        return None
    if (
        snapshot.address is None
        or snapshot.recipient is None
        or snapshot.items is None
    ):
        return None

    existing = await uow.deliveries.get_by_order_id(snapshot.order_id)
    if existing is not None:
        return None

    delivery = Delivery.create(
        order_id=snapshot.order_id,
        address=snapshot.address,
        recipient=snapshot.recipient,
        items=snapshot.items,
        tenant_id=snapshot.tenant_id,
        now=now,
    )
    await uow.deliveries.add(delivery)
    return delivery.id.value
