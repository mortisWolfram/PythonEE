from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from modules.delivery.domain.events import (
    DELIVERY_ASSIGNED_EVENT_TYPE,
    DELIVERY_COMPLETED_EVENT_TYPE,
    DeliveryAssigned,
    DeliveryCompleted,
)
from modules.delivery.domain.exceptions import (
    DeliveryNotAssignableError,
    DeliveryNotCompletableError,
    InvalidDeliveryItemError,
)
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
from shared.domain.aggregate_root import AggregateRoot


@dataclass
class OrderDeliverySnapshot:
    """Read model of an order as seen by the delivery module.

    Built from ``orders.events.order-placed.v1`` (address/recipient/items)
    and ``orders.events.order-shipped.v1`` (status). The snapshot is not a
    source of truth for the order; once a delivery is created the snapshot
    data is copied into the ``deliveries`` aggregate.
    """

    order_id: OrderId
    tenant_id: str | None = None
    address: Address | None = None
    recipient: Recipient | None = None
    items: list[DeliveryItem] | None = field(default=None)
    order_status: str | None = None
    shipped_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_complete(self) -> bool:
        """True when the order-placed snapshot arrived (address, recipient, items)."""
        return (
            self.address is not None
            and self.recipient is not None
            and bool(self.items)
        )


class Delivery(AggregateRoot[DeliveryId]):
    """Delivery aggregate root (one active delivery per order, ADR-0008).

    Transitions::

        pending_assignment --assign--> assigned --pick_up--> picked_up
        assigned|picked_up --complete--> delivered
    """

    def __init__(
        self,
        *,
        id: DeliveryId,
        order_id: OrderId,
        courier_id: CourierId | None,
        status: DeliveryStatus,
        address: Address,
        recipient: Recipient,
        items: list[DeliveryItem],
        assignment: CourierAssignment | None,
        created_at: datetime,
        assigned_at: datetime | None = None,
        picked_up_at: datetime | None = None,
        delivered_at: datetime | None = None,
        tenant_id: str | None = None,
        version: int = 1,
    ) -> None:
        super().__init__()
        self.id = id
        self.order_id = order_id
        self.courier_id = courier_id
        self.status = status
        self.address = address
        self.recipient = recipient
        self.items = items
        self.assignment = assignment
        self.created_at = created_at
        self.assigned_at = assigned_at
        self.picked_up_at = picked_up_at
        self.delivered_at = delivered_at
        self.tenant_id = tenant_id
        self.version = version

    @classmethod
    def create(
        cls,
        *,
        order_id: OrderId,
        address: Address,
        recipient: Recipient,
        items: Sequence[DeliveryItem],
        tenant_id: str | None = None,
        now: datetime | None = None,
    ) -> Delivery:
        """Create a new delivery in ``pending_assignment``.

        Creation is the result of an inbound order event, so it does not
        publish a domain event of its own.
        """
        if not items:
            raise InvalidDeliveryItemError("delivery must contain at least one item")

        moment = now or datetime.now(UTC)
        return cls(
            id=DeliveryId.generate(),
            order_id=order_id,
            courier_id=None,
            status=DeliveryStatus.PENDING_ASSIGNMENT,
            address=address,
            recipient=recipient,
            items=list(items),
            assignment=None,
            created_at=moment,
            tenant_id=tenant_id,
            version=1,
        )

    @property
    def items_count(self) -> int:
        """Number of distinct lines in the order (not the summed quantity)."""
        return len(self.items)

    def assign(
        self,
        *,
        courier_id: CourierId,
        mode: AssignmentMode | str,
        assigned_by: UUID | None,
        now: datetime,
    ) -> None:
        """Assign a courier.

        Idempotent for an already assigned delivery: a repeated event (or a
        duplicate sweeper iteration) is a no-op, not an error.
        """
        if self.status is DeliveryStatus.ASSIGNED:
            return
        if self.status is not DeliveryStatus.PENDING_ASSIGNMENT:
            raise DeliveryNotAssignableError(
                f"cannot assign a delivery in status {self.status.value!r}"
            )

        assignment_mode = mode if isinstance(mode, AssignmentMode) else AssignmentMode(mode)
        self.courier_id = courier_id
        self.status = DeliveryStatus.ASSIGNED
        self.assigned_at = now
        self.assignment = CourierAssignment(
            courier_id=courier_id,
            assigned_at=now,
            mode=assignment_mode,
            assigned_by=assigned_by,
        )
        self.version += 1
        self._record(
            DeliveryAssigned(
                event_type=DELIVERY_ASSIGNED_EVENT_TYPE,
                occurred_at=now,
                delivery_id=self.id,
                order_id=self.order_id,
                courier_id=courier_id,
                assigned_at=now,
            )
        )

    def pick_up(self, now: datetime) -> None:
        """Move an assigned delivery to ``picked_up`` (optional in the MVP)."""
        if self.status is not DeliveryStatus.ASSIGNED:
            raise DeliveryNotCompletableError(
                f"cannot pick up a delivery in status {self.status.value!r}"
            )
        self.status = DeliveryStatus.PICKED_UP
        self.picked_up_at = now
        self.version += 1

    def complete(self, now: datetime) -> bool:
        """Mark the delivery as delivered.

        Returns ``False`` when it is already delivered (idempotent replay)
        and raises ``DeliveryNotCompletableError`` for any other status.
        """
        if self.status is DeliveryStatus.DELIVERED:
            return False
        if self.status not in (DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP):
            raise DeliveryNotCompletableError(
                f"cannot complete a delivery in status {self.status.value!r}"
            )
        if self.courier_id is None:
            raise DeliveryNotCompletableError(
                "cannot complete a delivery without an assigned courier"
            )

        self.status = DeliveryStatus.DELIVERED
        self.delivered_at = now
        self.version += 1
        self._record(
            DeliveryCompleted(
                event_type=DELIVERY_COMPLETED_EVENT_TYPE,
                occurred_at=now,
                delivery_id=self.id,
                order_id=self.order_id,
                courier_id=self.courier_id,
                delivered_at=now,
            )
        )
        return True
