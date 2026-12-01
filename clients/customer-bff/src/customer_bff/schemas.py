"""Public catalog response models (mirror ``bff-openapi.yaml``)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Money(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: str = Field(pattern=r"^\d+(\.\d{1,2})?$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class CatalogItem(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    seller_id: UUID = Field(alias="sellerId")
    name: str
    price: Money
    available_quantity: int = Field(alias="availableQuantity", ge=0)


class CatalogPage(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[CatalogItem]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)


class Address(BaseModel):
    """``Address`` from ``bff-openapi.yaml`` / ``common.schema.json``."""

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


class CreateOrderItem(BaseModel):
    """Client checkout item; price/seller are deliberately not accepted."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    quantity: int = Field(ge=1, le=1000)


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[CreateOrderItem] = Field(min_length=1, max_length=100)
    delivery_address: Address = Field(alias="deliveryAddress")
    recipient: Recipient
    comment: str | None = Field(default=None, max_length=1000)


class OrderAccepted(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status: Literal["new"] = "new"
    status_url: str = Field(alias="statusUrl")
