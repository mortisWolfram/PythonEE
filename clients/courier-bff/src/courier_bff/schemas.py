"""Public courier response models (mirror ``bff-openapi.yaml``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

DeliveryStatus = Literal[
    "pending_assignment",
    "assigned",
    "picked_up",
    "delivered",
    "failed",
]


class Address(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    country: str = Field(min_length=2, max_length=2)
    city: str = Field(min_length=1, max_length=128)
    street: str = Field(min_length=1, max_length=256)
    building: str = Field(min_length=1, max_length=32)
    apartment: str | None = Field(default=None, max_length=32)
    postal_code: str = Field(alias="postalCode", min_length=3, max_length=16)


class Recipient(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=256)
    phone: str = Field(pattern=r"^\+?[0-9]{7,15}$")


class DeliveryOrderItem(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    name: str
    quantity: int = Field(ge=1)


class DeliveryOrderSummary(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items_count: int = Field(alias="itemsCount", ge=1)
    items: list[DeliveryOrderItem]


class Delivery(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    delivery_id: UUID = Field(alias="deliveryId")
    order_id: UUID = Field(alias="orderId")
    courier_id: UUID | None = Field(alias="courierId")
    status: DeliveryStatus
    address: Address
    recipient: Recipient
    order_summary: DeliveryOrderSummary = Field(alias="orderSummary")
    assigned_at: datetime | None = Field(default=None, alias="assignedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int = Field(ge=1)


class DeliveryPage(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[Delivery]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)


class DeliveryAccepted(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    delivery_id: UUID = Field(alias="deliveryId")
    status_url: str = Field(alias="statusUrl")
