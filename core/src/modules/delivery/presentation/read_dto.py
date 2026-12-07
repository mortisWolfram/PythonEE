"""Read-side response DTOs (wire format: camelCase).

Shapes mirror ``bff-openapi.yaml``: ``Delivery``/``DeliveryPage``. The
courier never sees prices, only the order composition.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from modules.delivery.application.queries import DeliveryPage
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.value_objects import Address, DeliveryItem, Recipient


class AddressDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    country: str
    city: str
    street: str
    building: str
    apartment: str | None = None
    postal_code: str = Field(alias="postalCode")

    @classmethod
    def from_address(cls, address: Address) -> AddressDTO:
        return cls(
            country=address.country,
            city=address.city,
            street=address.street,
            building=address.building,
            apartment=address.apartment,
            postal_code=address.postal_code,
        )


class RecipientDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    name: str
    phone: str

    @classmethod
    def from_recipient(cls, recipient: Recipient) -> RecipientDTO:
        return cls(name=recipient.name, phone=recipient.phone)


class DeliveryOrderItemDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    product_id: UUID = Field(alias="productId")
    name: str
    quantity: int = Field(ge=1)

    @classmethod
    def from_item(cls, item: DeliveryItem) -> DeliveryOrderItemDTO:
        return cls(
            product_id=item.product_id,
            name=item.name,
            quantity=item.quantity,
        )


class DeliveryOrderSummaryDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    items_count: int = Field(alias="itemsCount", ge=1)
    items: list[DeliveryOrderItemDTO]

    @classmethod
    def from_delivery(cls, delivery: Delivery) -> DeliveryOrderSummaryDTO:
        return cls(
            items_count=delivery.items_count,
            items=[DeliveryOrderItemDTO.from_item(item) for item in delivery.items],
        )


class DeliveryDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    delivery_id: UUID = Field(alias="deliveryId")
    order_id: UUID = Field(alias="orderId")
    courier_id: UUID | None = Field(default=None, alias="courierId")
    status: str
    address: AddressDTO
    recipient: RecipientDTO
    order_summary: DeliveryOrderSummaryDTO = Field(alias="orderSummary")
    assigned_at: datetime | None = Field(default=None, alias="assignedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int = Field(ge=1)

    @classmethod
    def from_delivery(cls, delivery: Delivery) -> DeliveryDTO:
        return cls(
            delivery_id=delivery.id.value,
            order_id=delivery.order_id.value,
            courier_id=(
                delivery.courier_id.value
                if delivery.courier_id is not None
                else None
            ),
            status=delivery.status.value,
            address=AddressDTO.from_address(delivery.address),
            recipient=RecipientDTO.from_recipient(delivery.recipient),
            order_summary=DeliveryOrderSummaryDTO.from_delivery(delivery),
            assigned_at=delivery.assigned_at,
            delivered_at=delivery.delivered_at,
            version=delivery.version,
        )


class DeliveryPageDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    items: list[DeliveryDTO]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)

    @classmethod
    def from_page(cls, page: DeliveryPage) -> DeliveryPageDTO:
        return cls(
            items=[DeliveryDTO.from_delivery(delivery) for delivery in page.items],
            page=page.page,
            page_size=page.page_size,
            total=page.total,
        )
