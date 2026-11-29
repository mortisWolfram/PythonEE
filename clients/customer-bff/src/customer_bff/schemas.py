"""Public catalog response models (mirror ``bff-openapi.yaml``)."""

from __future__ import annotations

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
