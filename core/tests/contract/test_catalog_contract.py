"""Contract tests: core catalog wire format vs. the public BFF OpenAPI."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import jsonschema
import pytest
import yaml

from modules.catalog.application.queries import ProductPage
from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.presentation.dto import CatalogPageDTO

pytestmark = pytest.mark.contract

OPENAPI_PATH = (
    Path(__file__).resolve().parents[3]
    / "doc"
    / "contracts"
    / "bff-openapi.yaml"
)


def _resolve(node: Any, components: dict[str, Any]) -> Any:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            return _resolve(components[ref.rsplit("/", 1)[-1]], components)
        return {key: _resolve(value, components) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(item, components) for item in node]
    return node


def _schema(name: str, components: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve({"$ref": f"#/components/schemas/{name}"}, components)
    assert isinstance(resolved, dict)
    return resolved


@pytest.fixture(scope="module")
def components() -> dict[str, Any]:
    document = yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))
    return document["components"]["schemas"]


def _product() -> Product:
    return Product(
        id=ProductId(UUID("4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f")),
        seller_id=SellerId(UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")),
        name=ProductName("Widget"),
        price=Money.of("100.00"),
        quantity=10,
    )


def test_catalog_page_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = CatalogPageDTO.from_page(
        ProductPage(items=[_product()], page=1, page_size=20, total=1)
    ).model_dump(by_alias=True, mode="json")

    page_schema = _schema("CatalogPage", components)
    jsonschema.validate(instance=payload, schema=page_schema)

    assert set(payload) == set(page_schema["required"])
    assert set(payload["items"][0]) == set(
        _schema("CatalogItem", components)["required"]
    )
    assert set(payload["items"][0]["price"]) == set(
        _schema("Money", components)["required"]
    )
