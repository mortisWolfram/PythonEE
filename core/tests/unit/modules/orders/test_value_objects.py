from __future__ import annotations

from uuid import uuid4

import pytest

from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import (
    InvalidDeliveryAddressError,
    InvalidOrderCommentError,
    InvalidProductNameError,
    InvalidRecipientError,
)
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)


def _address(**overrides: object) -> DeliveryAddress:
    data: dict[str, object] = {
        "country": "RU",
        "city": "Москва",
        "street": "Тверская",
        "building": "1",
        "apartment": "10",
        "postal_code": "101000",
    }
    data.update(overrides)
    return DeliveryAddress(**data)  # type: ignore[arg-type]


def test_product_name_strips_and_validates() -> None:
    name = ProductName("  Widget  ")
    assert name.value == "Widget"


@pytest.mark.parametrize("value", ["", "   ", "x" * 256])
def test_product_name_rejects_invalid(value: str) -> None:
    with pytest.raises(InvalidProductNameError):
        ProductName(value)


def test_address_roundtrips_via_camel_case_dict() -> None:
    address = _address()

    data = address.to_dict()

    assert data == {
        "country": "RU",
        "city": "Москва",
        "street": "Тверская",
        "building": "1",
        "postalCode": "101000",
        "apartment": "10",
    }
    assert DeliveryAddress.from_dict(data) == address


def test_address_omits_empty_apartment() -> None:
    address = _address(apartment=None)
    assert "apartment" not in address.to_dict()
    assert DeliveryAddress.from_dict(address.to_dict()) == address


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("country", "R"),
        ("country", "RUS"),
        ("city", ""),
        ("city", "x" * 129),
        ("street", ""),
        ("building", ""),
        ("apartment", "x" * 33),
        ("postal_code", "12"),
        ("postal_code", "x" * 17),
    ],
)
def test_address_rejects_invalid_fields(field: str, value: str) -> None:
    with pytest.raises(InvalidDeliveryAddressError):
        _address(**{field: value})


def test_recipient_roundtrips_and_strips_name() -> None:
    recipient = Recipient(name="  Иван Иванов  ", phone="+79990000000")
    assert recipient.name == "Иван Иванов"
    assert recipient.to_dict() == {
        "name": "Иван Иванов",
        "phone": "+79990000000",
    }
    assert Recipient.from_dict(recipient.to_dict()) == recipient


@pytest.mark.parametrize("phone", ["123", "+7 999 000 00 00", "abcdefgh", "+1234567890123456"])
def test_recipient_rejects_invalid_phone(phone: str) -> None:
    with pytest.raises(InvalidRecipientError):
        Recipient(name="Иван", phone=phone)


def test_recipient_rejects_empty_name() -> None:
    with pytest.raises(InvalidRecipientError):
        Recipient(name="   ", phone="+79990000000")


def test_address_strips_whitespace_on_every_field() -> None:
    address = _address(
        country=" RU ",
        city="  Москва  ",
        street="  Тверская  ",
        building="  1  ",
        apartment="  10  ",
        postal_code="  101000  ",
    )

    assert address.country == "RU"
    assert address.city == "Москва"
    assert address.street == "Тверская"
    assert address.building == "1"
    assert address.apartment == "10"
    assert address.postal_code == "101000"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("country", "RU"),  # exactly 2
        ("city", "x"),  # 1
        ("city", "x" * 128),  # 128
        ("street", "x"),  # 1
        ("street", "x" * 256),  # 256
        ("building", "x"),  # 1
        ("building", "x" * 32),  # 32
        ("apartment", "x" * 32),  # 32
        ("postal_code", "123"),  # 3
        ("postal_code", "x" * 16),  # 16
    ],
)
def test_address_accepts_boundary_lengths(field: str, value: str) -> None:
    _address(**{field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("country", ""),  # 0 != 2
        ("street", "x" * 257),  # 257 > 256
        ("building", "x" * 33),  # 33 > 32
    ],
)
def test_address_rejects_out_of_range_lengths(field: str, value: str) -> None:
    with pytest.raises(InvalidDeliveryAddressError):
        _address(**{field: value})


@pytest.mark.parametrize("apartment", [None, "", "   "])
def test_address_normalizes_blank_apartment_to_none(apartment: str | None) -> None:
    assert _address(apartment=apartment).apartment is None


@pytest.mark.parametrize("postal_code", ["123", "x" * 16])
def test_address_accepts_valid_postal_code(postal_code: str) -> None:
    assert _address(postal_code=postal_code).postal_code == postal_code


@pytest.mark.parametrize(
    "phone",
    [
        "+79990000000",
        "1234567",  # 7 digits
        "123456789012345",  # 15 digits
    ],
)
def test_recipient_accepts_valid_phone(phone: str) -> None:
    assert Recipient(name="Иван", phone=phone).phone == phone


@pytest.mark.parametrize(
    "phone",
    [
        "123456",  # 6 digits: too short
        "1234567890123456",  # 16 digits: too long
        "+123456",  # 6 digits with plus
        "(7999)000-00-00",  # parentheses and dashes
        "+7 (999) 000-00-00",  # spaces and parentheses
        "call-me",  # letters
    ],
)
def test_recipient_rejects_invalid_phone_formats(phone: str) -> None:
    with pytest.raises(InvalidRecipientError):
        Recipient(name="Иван", phone=phone)


def test_product_name_accepts_255_characters() -> None:
    assert ProductName("x" * 255).value == "x" * 255


def _order_with_comment(comment: str | None) -> Order:
    return Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[
            OrderItem(
                product_id=ProductId(uuid4()),
                seller_id=SellerId(uuid4()),
                name=ProductName("Widget"),
                quantity=1,
                unit_price=Money.of("100.00"),
            )
        ],
        delivery_address=_address(),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
        comment=comment,
    )


def test_comment_accepts_1000_characters() -> None:
    order = _order_with_comment("x" * 1000)
    assert order.comment == "x" * 1000


def test_comment_rejects_1001_characters() -> None:
    with pytest.raises(InvalidOrderCommentError):
        _order_with_comment("x" * 1001)
