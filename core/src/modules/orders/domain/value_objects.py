from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from modules.orders.domain.exceptions import (
    InvalidDeliveryAddressError,
    InvalidOrderItemError,
    InvalidProductNameError,
    InvalidRecipientError,
)
from shared.domain.value_object import ValueObject

_PHONE_PATTERN = re.compile(r"^\+?[0-9]{7,15}$")


@dataclass(frozen=True)
class OrderId(ValueObject):
    value: UUID

    @classmethod
    def generate(cls) -> OrderId:
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class CustomerId(ValueObject):
    value: UUID

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class SellerId(ValueObject):
    value: UUID

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class ProductId(ValueObject):
    value: UUID

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class ProductName(ValueObject):
    """Snapshot of a product name taken from the catalog at checkout."""

    value: str

    def __post_init__(self) -> None:
        stripped = self.value.strip()
        if not stripped:
            raise InvalidProductNameError("product name must not be empty")
        if len(stripped) > 255:
            raise InvalidProductNameError(f"product name too long: {len(stripped)} > 255")
        object.__setattr__(self, "value", stripped)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class DeliveryAddress(ValueObject):
    """Immutable delivery address (snapshot on the order).

    ``to_dict``/``from_dict`` use the wire format (camelCase) because the
    address is persisted as JSON and later exposed by the read API.
    """

    country: str
    city: str
    street: str
    building: str
    postal_code: str
    apartment: str | None = None

    def __post_init__(self) -> None:
        country = self.country.strip()
        city = self.city.strip()
        street = self.street.strip()
        building = self.building.strip()
        postal_code = self.postal_code.strip()
        apartment = self.apartment.strip() if self.apartment is not None else None
        if apartment == "":
            apartment = None

        if len(country) != 2:
            raise InvalidDeliveryAddressError("country must be exactly 2 characters")
        if not 1 <= len(city) <= 128:
            raise InvalidDeliveryAddressError("city must be between 1 and 128 characters")
        if not 1 <= len(street) <= 256:
            raise InvalidDeliveryAddressError(
                "street must be between 1 and 256 characters"
            )
        if not 1 <= len(building) <= 32:
            raise InvalidDeliveryAddressError(
                "building must be between 1 and 32 characters"
            )
        if apartment is not None and len(apartment) > 32:
            raise InvalidDeliveryAddressError("apartment must be at most 32 characters")
        if not 3 <= len(postal_code) <= 16:
            raise InvalidDeliveryAddressError(
                "postalCode must be between 3 and 16 characters"
            )

        object.__setattr__(self, "country", country)
        object.__setattr__(self, "city", city)
        object.__setattr__(self, "street", street)
        object.__setattr__(self, "building", building)
        object.__setattr__(self, "postal_code", postal_code)
        object.__setattr__(self, "apartment", apartment)

    def to_dict(self) -> dict[str, str]:
        data = {
            "country": self.country,
            "city": self.city,
            "street": self.street,
            "building": self.building,
            "postalCode": self.postal_code,
        }
        if self.apartment is not None:
            data["apartment"] = self.apartment
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> DeliveryAddress:
        return cls(
            country=str(data["country"]),
            city=str(data["city"]),
            street=str(data["street"]),
            building=str(data["building"]),
            postal_code=str(data["postalCode"]),
            apartment=(
                str(data["apartment"]) if data.get("apartment") is not None else None
            ),
        )


@dataclass(frozen=True)
class Recipient(ValueObject):
    """Snapshot of the delivery recipient (name + phone)."""

    name: str
    phone: str

    def __post_init__(self) -> None:
        name = self.name.strip()
        phone = self.phone.strip()
        if not 1 <= len(name) <= 256:
            raise InvalidRecipientError("recipient name must be between 1 and 256 characters")
        if not _PHONE_PATTERN.fullmatch(phone):
            raise InvalidRecipientError(f"invalid phone: {phone!r}")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "phone", phone)

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "phone": self.phone}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> Recipient:
        return cls(name=str(data["name"]), phone=str(data["phone"]))


@dataclass(frozen=True)
class Money(ValueObject):
    """Monetary amount in minor units avoided for now - store as Decimal.

    Invariants: amount >= 0, currency is a 3-letter ISO-like code.
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise InvalidOrderItemError(f"amount must be >= 0, got {self.amount}")
        if len(self.currency) != 3 or not self.currency.isupper():
            raise InvalidOrderItemError(f"invalid currency code: {self.currency!r}")

    @classmethod
    def of(cls, amount: str | int | Decimal, currency: str = "RUB") -> Money:
        return cls(amount=Decimal(str(amount)), currency=currency)

    def __add__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise InvalidOrderItemError(
                f"cannot add {self.currency} and {other.currency}"
            )
        return Money(self.amount + other.amount, self.currency)

    def __mul__(self, factor: int) -> Money:
        if factor < 0:
            raise InvalidOrderItemError(f"factor must be >= 0, got {factor}")
        return Money(self.amount * factor, self.currency)

    def __str__(self) -> str:
        return f"{self.amount:.2f} {self.currency}"


class OrderStatus(StrEnum):
    CREATED = "created"
    PARTIALLY_SHIPPED = "partially_shipped"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
