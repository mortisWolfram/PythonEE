"""Public seller response models (mirror ``bff-openapi.yaml``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

OrderStatus = Literal["new", "partially_shipped", "shipped", "delivered"]


class Money(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: str = Field(pattern=r"^\d+(\.\d{1,2})?$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class SellerOrderItem(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    name: str
    quantity: int = Field(ge=1)
    unit_price: Money = Field(alias="unitPrice")
    shipped: bool


class SellerOrder(BaseModel):
    """Order as seen by a seller: own items only, no customer PII."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status: OrderStatus
    items: list[SellerOrderItem]
    created_at: datetime = Field(alias="createdAt")
    shipped_at: datetime | None = Field(default=None, alias="shippedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int = Field(ge=1)


class SellerOrderPage(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[SellerOrder]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)


class ShipAccepted(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status_url: str = Field(alias="statusUrl")
