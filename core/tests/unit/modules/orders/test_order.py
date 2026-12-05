from datetime import UTC, datetime
from uuid import uuid4

import pytest

from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.events import OrderPlaced, OrderShipped, OrderStatusChanged
from modules.orders.domain.exceptions import (
    AccessDeniedError,
    CannotDeliverOrderError,
    CannotShipOrderError,
    EmptyOrderError,
)
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)


def _address() -> DeliveryAddress:
    return DeliveryAddress(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _item(
    seller_id: SellerId,
    *,
    product_id: ProductId | None = None,
    name: str = "Widget",
    quantity: int = 1,
    unit_price: str = "100.00",
) -> OrderItem:
    return OrderItem(
        product_id=product_id or ProductId(uuid4()),
        seller_id=seller_id,
        name=ProductName(name),
        quantity=quantity,
        unit_price=Money.of(unit_price),
    )


def _order(
    *,
    customer_id: CustomerId | None = None,
) -> Order:
    seller = SellerId(uuid4())
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=customer_id or CustomerId(uuid4()),
        items=[_item(seller)],
        delivery_address=_address(),
        recipient=_recipient(),
    )
    return order


def _order_with_two_sellers() -> Order:
    return Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[
            _item(SellerId(uuid4())),
            _item(SellerId(uuid4())),
        ],
        delivery_address=_address(),
        recipient=_recipient(),
    )


def test_create_emits_order_placed() -> None:
    order = _order()
    events = order.pull_events()
    assert len(events) == 1
    assert isinstance(events[0], OrderPlaced)
    placed = events[0]
    assert placed.order_id == order.id
    assert placed.customer_id == order.customer_id
    assert len(placed.items) == 1
    assert placed.items[0].name == ProductName("Widget")
    assert placed.total_amount == Money.of("100.00")
    assert placed.placed_at.tzinfo is not None
    assert placed.delivery_address == order.delivery_address
    assert placed.recipient == order.recipient
    assert placed.comment is None


def test_create_placed_event_snapshots_every_item() -> None:
    """One ``OrderPlaced`` per order, carrying an immutable line snapshot.

    The event must repeat name / quantity / price / seller of *each* line as
    it was at checkout — the outbox mapper serialises exactly this tuple, so
    a later catalog rename or a ``ship()`` must not be observable here.
    """
    seller_a, seller_b = SellerId(uuid4()), SellerId(uuid4())
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[
            _item(seller_a, name="Widget", quantity=2, unit_price="100.00"),
            _item(seller_b, name="Гаджет", quantity=3, unit_price="50.00"),
        ],
        delivery_address=_address(),
        recipient=_recipient(),
    )

    events = order.pull_events()
    assert len(events) == 1
    (placed,) = events
    assert isinstance(placed, OrderPlaced)

    assert len(placed.items) == 2
    assert [i.name for i in placed.items] == [
        ProductName("Widget"),
        ProductName("Гаджет"),
    ]
    assert [i.quantity for i in placed.items] == [2, 3]
    assert [i.unit_price for i in placed.items] == [
        Money.of("100.00"),
        Money.of("50.00"),
    ]
    assert [i.seller_id for i in placed.items] == [seller_a, seller_b]
    assert [i.product_id for i in placed.items] == [
        order.items[0].product_id,
        order.items[1].product_id,
    ]
    assert placed.total_amount == Money.of("350.00")

    # Mutating the aggregate after the fact must not leak into the event.
    order.items[0].mark_shipped()
    order.items[0].name = ProductName("Переименовано")
    assert placed.items[0].quantity == 2
    assert placed.items[0].name == ProductName("Widget")


def test_create_keeps_events_snapshot_of_delivery_and_comment() -> None:
    address = _address()
    recipient = _recipient()
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[_item(SellerId(uuid4()))],
        delivery_address=address,
        recipient=recipient,
        comment="Позвонить за час",
    )

    (placed,) = order.pull_events()
    assert isinstance(placed, OrderPlaced)
    assert placed.delivery_address == address
    assert placed.recipient == recipient
    assert placed.comment == "Позвонить за час"


def test_create_uses_supplied_order_id() -> None:
    order_id = OrderId(uuid4())
    order = Order.create(
        order_id=order_id,
        customer_id=CustomerId(uuid4()),
        items=[_item(SellerId(uuid4()))],
        delivery_address=_address(),
        recipient=_recipient(),
    )
    assert order.id == order_id


def test_create_empty_raises() -> None:
    with pytest.raises(EmptyOrderError):
        Order.create(
            order_id=OrderId.generate(),
            customer_id=CustomerId(uuid4()),
            items=[],
            delivery_address=_address(),
            recipient=_recipient(),
        )


def test_total_amount_sums_items() -> None:
    seller = SellerId(uuid4())
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[
            _item(seller, quantity=2, unit_price="50.00"),
            _item(seller, quantity=3, unit_price="10.00"),
        ],
        delivery_address=_address(),
        recipient=_recipient(),
    )
    assert order.total_amount() == Money.of("130.00")


def test_new_order_status_created() -> None:
    order = _order()
    assert order.status is OrderStatus.CREATED
    assert order.shipped_at is None
    assert order.version == 1


def test_ship_full_single_seller() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()

    order.ship(seller)

    assert order.status is OrderStatus.SHIPPED
    assert order.shipped_at is not None
    assert order.version == 2

    events = order.pull_events()
    assert len(events) == 2
    shipped, changed = events
    assert isinstance(shipped, OrderShipped)
    assert shipped.seller_id == seller
    assert len(shipped.shipped_item_ids) == 1
    assert shipped.order_status is OrderStatus.SHIPPED
    assert isinstance(changed, OrderStatusChanged)
    assert changed.from_status is OrderStatus.CREATED
    assert changed.to_status is OrderStatus.SHIPPED
    assert changed.changed_by_role == "seller"
    assert changed.changed_by_id == seller.value
    assert changed.reason == "seller_shipped"
    assert changed.version == 2


def test_ship_partial_with_two_sellers() -> None:
    order = _order_with_two_sellers()
    sellers = list(order.sellers())
    order.pull_events()

    order.ship(sellers[0])
    assert order.status is OrderStatus.PARTIALLY_SHIPPED
    assert order.shipped_at is None
    assert order.version == 2
    events = order.pull_events()
    assert len(events) == 2
    shipped, changed = events
    assert isinstance(shipped, OrderShipped)
    assert shipped.seller_id == sellers[0]
    assert shipped.order_status is OrderStatus.PARTIALLY_SHIPPED
    assert isinstance(changed, OrderStatusChanged)
    assert changed.from_status is OrderStatus.CREATED
    assert changed.to_status is OrderStatus.PARTIALLY_SHIPPED

    order.ship(sellers[1])
    # Compare the value: mypy narrows ``order.status`` to PARTIALLY_SHIPPED
    # after the first ship(), while ship() widens it again at runtime.
    assert order.status.value == OrderStatus.SHIPPED.value
    assert order.shipped_at is not None
    assert order.version == 3
    events = order.pull_events()
    assert len(events) == 2
    _, changed = events
    assert isinstance(changed, OrderStatusChanged)
    assert changed.from_status is OrderStatus.PARTIALLY_SHIPPED
    assert changed.to_status is OrderStatus.SHIPPED
    assert changed.version == 3


def test_ship_twice_same_seller_raises() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()
    order.ship(seller)
    order.pull_events()

    with pytest.raises(CannotShipOrderError):
        order.ship(seller)


def test_ship_unknown_seller_raises() -> None:
    order = _order()
    with pytest.raises(AccessDeniedError):
        order.ship(SellerId(uuid4()))


def test_new_order_has_no_delivered_at() -> None:
    order = _order()
    assert order.delivered_at is None


def test_deliver_shipped_order_transitions_and_emits_event() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()
    order.ship(seller)
    order.pull_events()

    courier_id = uuid4()
    delivered_at = datetime.now(UTC)

    result = order.deliver(courier_id, delivered_at)

    assert result is True
    assert order.status is OrderStatus.DELIVERED
    assert order.delivered_at == delivered_at
    assert order.version == 3

    (changed,) = order.pull_events()
    assert isinstance(changed, OrderStatusChanged)
    assert changed.event_type == "orders.events.order-status-changed"
    assert changed.occurred_at == delivered_at
    assert changed.changed_at == delivered_at
    assert changed.from_status is OrderStatus.SHIPPED
    assert changed.to_status is OrderStatus.DELIVERED
    assert changed.changed_by_role == "courier"
    assert changed.changed_by_id == courier_id
    assert changed.reason == "delivery_completed"
    assert changed.version == 3


def test_deliver_twice_is_idempotent_noop() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()
    order.ship(seller)
    order.pull_events()

    delivered_at = datetime.now(UTC)
    assert order.deliver(uuid4(), delivered_at) is True
    order.pull_events()

    assert order.deliver(uuid4(), datetime.now(UTC)) is False
    assert order.status is OrderStatus.DELIVERED
    assert order.delivered_at == delivered_at
    assert order.version == 3
    assert order.pull_events() == []


def test_deliver_created_order_raises() -> None:
    order = _order()
    with pytest.raises(CannotDeliverOrderError):
        order.deliver(uuid4(), datetime.now(UTC))

    assert order.status is OrderStatus.CREATED
    assert order.delivered_at is None
    assert order.version == 1


def test_deliver_partially_shipped_order_raises() -> None:
    order = _order_with_two_sellers()
    sellers = list(order.sellers())
    order.pull_events()
    order.ship(sellers[0])
    assert order.status is OrderStatus.PARTIALLY_SHIPPED

    with pytest.raises(CannotDeliverOrderError):
        order.deliver(uuid4(), datetime.now(UTC))

    assert order.status is OrderStatus.PARTIALLY_SHIPPED
    assert order.delivered_at is None


def test_ship_after_delivered_raises() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()
    order.ship(seller)
    order.pull_events()
    order.deliver(uuid4(), datetime.now(UTC))

    with pytest.raises(CannotShipOrderError):
        order.ship(seller)


def test_pull_events_clears_buffer() -> None:
    order = _order()
    assert len(order.pull_events()) == 1
    assert order.pull_events() == []
