from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.events import DeliveryAssigned, DeliveryCompleted
from modules.delivery.domain.exceptions import (
    DeliveryNotAssignableError,
    DeliveryNotCompletableError,
    InvalidAddressError,
    InvalidDeliveryItemError,
    InvalidRecipientError,
)
from modules.delivery.domain.value_objects import (
    Address,
    AssignmentMode,
    CourierId,
    DeliveryItem,
    DeliveryStatus,
    OrderId,
    Recipient,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _address() -> Address:
    return Address(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _items() -> list[DeliveryItem]:
    return [DeliveryItem(product_id=uuid4(), name="Widget", quantity=2)]


def _delivery() -> Delivery:
    return Delivery.create(
        order_id=OrderId(uuid4()),
        address=_address(),
        recipient=_recipient(),
        items=_items(),
        tenant_id="tenant-1",
        now=NOW,
    )


# value objects


def test_address_roundtrip_wire_format() -> None:
    address = _address()

    assert address.to_dict() == {
        "country": "RU",
        "city": "Москва",
        "street": "Тверская",
        "building": "1",
        "postalCode": "101000",
        "apartment": "10",
    }
    assert Address.from_dict(address.to_dict()) == address


def test_address_without_apartment_omits_it() -> None:
    address = Address(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        postal_code="101000",
    )

    assert "apartment" not in address.to_dict()
    assert Address.from_dict(address.to_dict()).apartment is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"country": "RUS"},
        {"city": ""},
        {"street": "x" * 257},
        {"building": ""},
        {"postal_code": "12"},
    ],
)
def test_address_invariants(kwargs: dict[str, str]) -> None:
    base = {
        "country": "RU",
        "city": "Москва",
        "street": "Тверская",
        "building": "1",
        "postal_code": "101000",
    }
    base.update(kwargs)

    with pytest.raises(InvalidAddressError):
        Address(**base)


def test_recipient_strips_and_validates_phone() -> None:
    recipient = Recipient(name="  Иван  ", phone=" +79990000000 ")

    assert recipient.name == "Иван"
    assert recipient.phone == "+79990000000"
    assert recipient.to_dict() == {"name": "Иван", "phone": "+79990000000"}


@pytest.mark.parametrize("phone", ["123", "abc", "+1234567890123456"])
def test_recipient_rejects_invalid_phone(phone: str) -> None:
    with pytest.raises(InvalidRecipientError):
        Recipient(name="Иван", phone=phone)


def test_delivery_item_drops_nothing_and_validates_quantity() -> None:
    product_id = uuid4()
    item = DeliveryItem(product_id=product_id, name=" Widget ", quantity=3)

    assert item.name == "Widget"
    assert item.to_dict() == {
        "productId": str(product_id),
        "name": "Widget",
        "quantity": 3,
    }
    assert DeliveryItem.from_dict(item.to_dict()) == item

    with pytest.raises(InvalidDeliveryItemError):
        DeliveryItem(product_id=product_id, name="Widget", quantity=0)


# aggregate


def test_create_is_pending_and_publishes_no_event() -> None:
    delivery = _delivery()

    assert delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert delivery.version == 1
    assert delivery.courier_id is None
    assert delivery.assignment is None
    assert delivery.created_at == NOW
    assert delivery.items_count == 1
    assert delivery.pull_events() == []


def test_create_requires_at_least_one_item() -> None:
    with pytest.raises(InvalidDeliveryItemError):
        Delivery.create(
            order_id=OrderId(uuid4()),
            address=_address(),
            recipient=_recipient(),
            items=[],
        )


def test_assign_transitions_and_records_event() -> None:
    delivery = _delivery()
    courier_id = CourierId(uuid4())
    actor = uuid4()
    later = NOW + timedelta(minutes=1)

    delivery.assign(
        courier_id=courier_id,
        mode=AssignmentMode.MANUAL,
        assigned_by=actor,
        now=later,
    )

    assert delivery.status is DeliveryStatus.ASSIGNED
    assert delivery.courier_id == courier_id
    assert delivery.assigned_at == later
    assert delivery.version == 2
    assert delivery.assignment is not None
    assert delivery.assignment.mode is AssignmentMode.MANUAL
    assert delivery.assignment.assigned_by == actor

    (event,) = delivery.pull_events()
    assert isinstance(event, DeliveryAssigned)
    assert event.event_type == "delivery.events.delivery-assigned"
    assert event.delivery_id == delivery.id
    assert event.order_id == delivery.order_id
    assert event.courier_id == courier_id
    assert event.assigned_at == later


def test_repeated_assign_is_a_noop() -> None:
    delivery = _delivery()
    delivery.assign(
        courier_id=CourierId(uuid4()),
        mode="auto",
        assigned_by=None,
        now=NOW,
    )
    delivery.pull_events()

    delivery.assign(
        courier_id=CourierId(uuid4()),
        mode="manual",
        assigned_by=uuid4(),
        now=NOW + timedelta(minutes=5),
    )

    assert delivery.status is DeliveryStatus.ASSIGNED
    assert delivery.version == 2
    assert delivery.pull_events() == []


def test_pick_up_requires_assigned_state() -> None:
    delivery = _delivery()

    with pytest.raises(DeliveryNotCompletableError):
        delivery.pick_up(NOW)

    delivery.assign(
        courier_id=CourierId(uuid4()), mode="auto", assigned_by=None, now=NOW
    )
    later = NOW + timedelta(minutes=1)
    delivery.pick_up(later)

    assert delivery.status is DeliveryStatus.PICKED_UP
    assert delivery.picked_up_at == later
    assert delivery.version == 3


def test_complete_from_assigned_records_event() -> None:
    delivery = _delivery()
    courier_id = CourierId(uuid4())
    delivery.assign(
        courier_id=courier_id, mode="auto", assigned_by=None, now=NOW
    )
    delivery.pull_events()
    later = NOW + timedelta(minutes=10)

    assert delivery.complete(later) is True

    assert delivery.status is DeliveryStatus.DELIVERED
    assert delivery.delivered_at == later
    assert delivery.version == 3

    (event,) = delivery.pull_events()
    assert isinstance(event, DeliveryCompleted)
    assert event.event_type == "delivery.events.delivery-completed"
    assert event.delivery_id == delivery.id
    assert event.order_id == delivery.order_id
    assert event.courier_id == courier_id
    assert event.delivered_at == later


def test_complete_twice_returns_false_without_event() -> None:
    delivery = _delivery()
    delivery.assign(
        courier_id=CourierId(uuid4()), mode="auto", assigned_by=None, now=NOW
    )
    delivery.complete(NOW)
    delivery.pull_events()

    assert delivery.complete(NOW + timedelta(minutes=1)) is False
    assert delivery.version == 3
    assert delivery.pull_events() == []


def test_complete_from_pending_raises() -> None:
    delivery = _delivery()

    with pytest.raises(DeliveryNotCompletableError):
        delivery.complete(NOW)


def test_assign_after_delivery_raises() -> None:
    delivery = _delivery()
    delivery.assign(
        courier_id=CourierId(uuid4()), mode="auto", assigned_by=None, now=NOW
    )
    delivery.complete(NOW)

    with pytest.raises(DeliveryNotAssignableError):
        delivery.assign(
            courier_id=CourierId(uuid4()),
            mode="auto",
            assigned_by=None,
            now=NOW,
        )
