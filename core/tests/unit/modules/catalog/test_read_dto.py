from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from modules.catalog.application.queries import ProductPage
from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.presentation.dto import CatalogItemDTO, CatalogPageDTO


def _product() -> Product:
    return Product(
        id=ProductId(UUID("4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f")),
        seller_id=SellerId(UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")),
        name=ProductName("Widget"),
        price=Money.of("100"),
        quantity=10,
    )


def test_catalog_page_dto_uses_wire_names_and_two_decimal_money() -> None:
    dto = CatalogPageDTO.from_page(
        ProductPage(items=[_product()], page=1, page_size=20, total=1)
    )

    assert dto.model_dump(by_alias=True, mode="json") == {
        "items": [
            {
                "productId": "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f",
                "sellerId": "5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f",
                "name": "Widget",
                "price": {"amount": "100.00", "currency": "RUB"},
                "availableQuantity": 10,
            }
        ],
        "page": 1,
        "pageSize": 20,
        "total": 1,
    }


def test_catalog_page_dto_rejects_out_of_range_page_size() -> None:
    with pytest.raises(ValidationError):
        CatalogPageDTO(items=[], page=1, page_size=101, total=0)


def test_catalog_item_dto_keeps_quantity() -> None:
    item = CatalogItemDTO.from_product(_product())
    assert item.available_quantity == 10
