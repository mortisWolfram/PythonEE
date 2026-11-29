from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from modules.catalog.application.queries import ProductPage
from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import Money


class CreateProductPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    seller_id: UUID = Field(alias="sellerId")
    name: str = Field(min_length=1, max_length=255)
    price: str  # "100.00", converted via Money.of (RUB default)
    quantity: int = Field(ge=0)


class MoneyDTO(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount: str
    currency: str

    @classmethod
    def from_money(cls, money: Money) -> MoneyDTO:
        return cls(amount=f"{money.amount:.2f}", currency=money.currency)


class CatalogItemDTO(BaseModel):
    """Wire shape of one catalog item (matches ``CatalogItem`` in OpenAPI)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    product_id: UUID = Field(alias="productId")
    seller_id: UUID = Field(alias="sellerId")
    name: str
    price: MoneyDTO
    available_quantity: int = Field(alias="availableQuantity", ge=0)

    @classmethod
    def from_product(cls, product: Product) -> CatalogItemDTO:
        return cls(
            product_id=product.id.value,
            seller_id=product.seller_id.value,
            name=product.name.value,
            price=MoneyDTO.from_money(product.price),
            available_quantity=product.quantity,
        )


class CatalogPageDTO(BaseModel):
    """Wire shape of a catalog page (matches ``CatalogPage`` in OpenAPI)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    items: list[CatalogItemDTO]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)

    @classmethod
    def from_page(cls, page: ProductPage) -> CatalogPageDTO:
        return cls(
            items=[CatalogItemDTO.from_product(product) for product in page.items],
            page=page.page,
            page_size=page.page_size,
            total=page.total,
        )
