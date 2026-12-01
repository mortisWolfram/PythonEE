from uuid import uuid4

import pytest

from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.events import OrderPlaced, OrderShipped
from modules.orders.domain.exceptions import (
    AccessDeniedError,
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


def test_ship_full_single_seller() -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()

    order.ship(seller)

    assert order.status is OrderStatus.SHIPPED
    assert order.shipped_at is not None
    events = order.pull_events()
    assert len(events) == 1
    assert isinstance(events[0], OrderShipped)
    assert events[0].seller_id == seller
    assert len(events[0].shipped_item_ids) == 1


def test_ship_partial_with_two_sellers() -> None:
    order = _order_with_two_sellers()
    sellers = list(order.sellers())
    order.pull_events()

    order.ship(sellers[0])
    assert order.status is OrderStatus.PARTIALLY_SHIPPED
    assert order.shipped_at is None
    events = order.pull_events()
    assert len(events) == 1
    assert isinstance(events[0], OrderShipped)
    assert events[0].seller_id == sellers[0]

    order.ship(sellers[1])
    assert order.status is OrderStatus.SHIPPED
    assert order.shipped_at is not None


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


def test_pull_events_clears_buffer() -> None:
    order = _order()
    assert len(order.pull_events()) == 1
    assert order.pull_events() == []
