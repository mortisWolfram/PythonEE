from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from _fakes import FakeUnitOfWork, Storage, make_delivery

from modules.delivery.application.queries import (
    DeliveryActor,
    GetDelivery,
    ListDeliveries,
)
from modules.delivery.application.query_handlers import (
    GetDeliveryHandler,
    ListDeliveriesHandler,
)
from modules.delivery.application.unit_of_work import DeliveryUnitOfWork
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.exceptions import (
    AccessDeniedError,
    DeliveryNotFoundError,
)
from modules.delivery.domain.value_objects import (
    AssignmentMode,
    CourierId,
    DeliveryStatus,
)

COURIER_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
COURIER_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
TENANT = "tenant-1"
FOREIGN_TENANT = "tenant-2"
BASE = datetime(2026, 1, 1, tzinfo=UTC)


class _Harness:
    def __init__(self) -> None:
        self.storage = Storage()
        self.opened: list[bool] = []
        self.list_handler = ListDeliveriesHandler(self._make_uow)
        self.get_handler = GetDeliveryHandler(self._make_uow)

    def _make_uow(self) -> DeliveryUnitOfWork:
        self.opened.append(True)
        return FakeUnitOfWork(self.storage)


def _courier_actor(courier_id: UUID = COURIER_A) -> DeliveryActor:
    return DeliveryActor(role="courier", user_id=courier_id, tenant_id=TENANT)


def _seed(
    storage: Storage,
    *,
    courier_id: UUID | None = COURIER_A,
    status: DeliveryStatus = DeliveryStatus.ASSIGNED,
    tenant_id: str | None = TENANT,
    created_at: datetime = BASE,
) -> Delivery:
    delivery = make_delivery(tenant_id=tenant_id, created_at=created_at)
    if courier_id is not None:
        delivery.assign(
            courier_id=CourierId(courier_id),
            mode=AssignmentMode.AUTO,
            assigned_by=None,
            now=created_at,
        )
        delivery.pull_events()
        if status is DeliveryStatus.PICKED_UP:
            delivery.pick_up(created_at + timedelta(minutes=1))
        elif status is DeliveryStatus.DELIVERED:
            delivery.complete(created_at + timedelta(minutes=2))
        delivery.pull_events()
    storage.deliveries[delivery.id.value] = delivery
    return delivery


#  ListDeliveriesHandler


async def test_non_courier_is_denied_before_opening_uow() -> None:
    harness = _Harness()
    actor = DeliveryActor(role="customer", user_id=uuid4(), tenant_id=TENANT)

    with pytest.raises(AccessDeniedError):
        await harness.list_handler.handle(ListDeliveries(actor=actor))

    assert harness.opened == []


async def test_list_forces_courier_from_actor() -> None:
    harness = _Harness()
    own = _seed(harness.storage, courier_id=COURIER_A, created_at=BASE)
    _seed(harness.storage, courier_id=COURIER_B, created_at=BASE)

    page = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor(COURIER_A))
    )

    assert page.total == 1
    assert page.items == [own]


async def test_list_applies_tenant_and_status_filters() -> None:
    harness = _Harness()
    own = _seed(harness.storage, status=DeliveryStatus.ASSIGNED, created_at=BASE)
    _seed(harness.storage, status=DeliveryStatus.DELIVERED, created_at=BASE)
    _seed(
        harness.storage,
        tenant_id=FOREIGN_TENANT,
        status=DeliveryStatus.ASSIGNED,
        created_at=BASE,
    )

    assigned = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor(), status="assigned")
    )
    delivered = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor(), status="delivered")
    )

    assert assigned.total == 1
    assert assigned.items == [own]
    assert delivered.total == 1
    assert delivered.items[0].status is DeliveryStatus.DELIVERED


async def test_list_orders_by_created_at_desc_then_id() -> None:
    harness = _Harness()
    old = _seed(harness.storage, created_at=BASE)
    newest = _seed(harness.storage, created_at=BASE + timedelta(days=2))
    middle = _seed(harness.storage, created_at=BASE + timedelta(days=1))

    page = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor())
    )

    assert [delivery.id.value for delivery in page.items] == [
        newest.id.value,
        middle.id.value,
        old.id.value,
    ]


async def test_list_paginates_and_returns_total() -> None:
    harness = _Harness()
    seeded = [
        _seed(harness.storage, created_at=BASE + timedelta(days=i))
        for i in range(5)
    ]

    first = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor(), page=1, page_size=2)
    )
    third = await harness.list_handler.handle(
        ListDeliveries(actor=_courier_actor(), page=3, page_size=2)
    )

    assert first.total == 5
    assert first.page == 1
    assert first.page_size == 2
    assert [d.id.value for d in first.items] == [
        seeded[4].id.value,
        seeded[3].id.value,
    ]
    assert [d.id.value for d in third.items] == [seeded[0].id.value]


#  GetDeliveryHandler


async def test_get_non_courier_is_denied() -> None:
    harness = _Harness()
    delivery = _seed(harness.storage)
    actor = DeliveryActor(role="seller", user_id=uuid4(), tenant_id=TENANT)

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(
            GetDelivery(actor=actor, delivery_id=delivery.id.value)
        )

    assert harness.opened == []


async def test_get_unknown_delivery_raises_not_found() -> None:
    harness = _Harness()

    with pytest.raises(DeliveryNotFoundError):
        await harness.get_handler.handle(
            GetDelivery(actor=_courier_actor(), delivery_id=uuid4())
        )


async def test_get_foreign_tenant_is_hidden_as_not_found() -> None:
    harness = _Harness()
    delivery = _seed(harness.storage, tenant_id=FOREIGN_TENANT)

    with pytest.raises(DeliveryNotFoundError):
        await harness.get_handler.handle(
            GetDelivery(actor=_courier_actor(), delivery_id=delivery.id.value)
        )


async def test_get_delivery_of_another_courier_is_denied() -> None:
    harness = _Harness()
    delivery = _seed(harness.storage, courier_id=COURIER_B)

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(
            GetDelivery(actor=_courier_actor(COURIER_A), delivery_id=delivery.id.value)
        )


async def test_get_own_delivery_returns_it() -> None:
    harness = _Harness()
    delivery = _seed(harness.storage, courier_id=COURIER_A)

    result = await harness.get_handler.handle(
        GetDelivery(actor=_courier_actor(), delivery_id=delivery.id.value)
    )

    assert result is delivery


async def test_get_tenant_less_delivery_is_visible_to_tenant_caller() -> None:
    harness = _Harness()
    delivery = _seed(harness.storage, tenant_id=None)

    result = await harness.get_handler.handle(
        GetDelivery(actor=_courier_actor(), delivery_id=delivery.id.value)
    )

    assert result is delivery
