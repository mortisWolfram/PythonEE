from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from modules.delivery.domain.exceptions import (
    InvalidAddressError,
    InvalidDeliveryItemError,
    InvalidRecipientError,
)
from shared.domain.value_object import ValueObject

_PHONE_PATTERN = re.compile(r"^\+?[0-9]{7,15}$")


@dataclass(frozen=True)
class DeliveryId(ValueObject):
    value: UUID

    @classmethod
    def generate(cls) -> DeliveryId:
        return cls(uuid4())

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class OrderId(ValueObject):
    """Local copy of the order identity.

    ``delivery`` never imports the ``orders`` module: it only keeps the
    identifier of the order it was created for (logical, cross-module
    reference without a database foreign key).
    """

    value: UUID

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class CourierId(ValueObject):
    value: UUID

    def __str__(self) -> str:
        return str(self.value)


class DeliveryStatus(StrEnum):
    PENDING_ASSIGNMENT = "pending_assignment"
    ASSIGNED = "assigned"
    PICKED_UP = "picked_up"
    DELIVERED = "delivered"
    FAILED = "failed"


class AssignmentMode(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


@dataclass(frozen=True)
class Address(ValueObject):
    """Immutable delivery address (snapshot taken from the order).

    Mirrors the invariants of ``orders.domain.DeliveryAddress`` but stays a
    delivery-local type: the modules share the wire contract, not classes.
    ``to_dict``/``from_dict`` use the camelCase wire format because the
    address is persisted as JSON and exposed by the read API.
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
            raise InvalidAddressError("country must be exactly 2 characters")
        if not 1 <= len(city) <= 128:
            raise InvalidAddressError("city must be between 1 and 128 characters")
        if not 1 <= len(street) <= 256:
            raise InvalidAddressError("street must be between 1 and 256 characters")
        if not 1 <= len(building) <= 32:
            raise InvalidAddressError("building must be between 1 and 32 characters")
        if apartment is not None and len(apartment) > 32:
            raise InvalidAddressError("apartment must be at most 32 characters")
        if not 3 <= len(postal_code) <= 16:
            raise InvalidAddressError("postalCode must be between 3 and 16 characters")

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
    def from_dict(cls, data: Mapping[str, object]) -> Address:
        apartment = data.get("apartment")
        return cls(
            country=str(data["country"]),
            city=str(data["city"]),
            street=str(data["street"]),
            building=str(data["building"]),
            postal_code=str(data["postalCode"]),
            apartment=str(apartment) if apartment is not None else None,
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
            raise InvalidRecipientError(
                "recipient name must be between 1 and 256 characters"
            )
        if not _PHONE_PATTERN.fullmatch(phone):
            raise InvalidRecipientError(f"invalid phone: {phone!r}")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "phone", phone)

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "phone": self.phone}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Recipient:
        return cls(name=str(data["name"]), phone=str(data["phone"]))


@dataclass(frozen=True)
class DeliveryItem(ValueObject):
    """A line the courier needs to hand over: product, name and quantity.

    Prices and sellers are deliberately not part of the delivery snapshot:
    the courier must not see them (see core-read-api §2.6).
    """

    product_id: UUID
    name: str
    quantity: int

    def __post_init__(self) -> None:
        name = self.name.strip()
        if not name:
            raise InvalidDeliveryItemError("item name must not be empty")
        if len(name) > 255:
            raise InvalidDeliveryItemError(
                f"item name too long: {len(name)} > 255"
            )
        if self.quantity <= 0:
            raise InvalidDeliveryItemError(
                f"quantity must be > 0, got {self.quantity}"
            )
        object.__setattr__(self, "name", name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "productId": str(self.product_id),
            "name": self.name,
            "quantity": self.quantity,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> DeliveryItem:
        return cls(
            product_id=UUID(str(data["productId"])),
            name=str(data["name"]),
            quantity=int(str(data["quantity"])),
        )


@dataclass(frozen=True)
class CourierAssignment(ValueObject):
    """Value object describing how and by whom the courier was assigned."""

    courier_id: CourierId
    assigned_at: datetime
    mode: AssignmentMode
    assigned_by: UUID | None = None
