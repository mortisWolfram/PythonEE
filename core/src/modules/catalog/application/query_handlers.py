from __future__ import annotations

from collections.abc import Callable

from modules.catalog.application.queries import (
    GetProduct,
    GetProductsByIds,
    ListProducts,
    ProductPage,
)
from modules.catalog.application.unit_of_work import ProductUnitOfWork
from modules.catalog.domain.entities import Product
from modules.catalog.domain.exceptions import ProductNotFoundError
from modules.catalog.domain.value_objects import ProductId, SellerId
from shared.application.query_handler import QueryHandler


class ListProductsHandler(QueryHandler[ListProducts, ProductPage]):
    def __init__(self, uow_factory: Callable[[], ProductUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: ListProducts) -> ProductPage:
        seller_id = SellerId(query.seller_id) if query.seller_id is not None else None
        async with self._uow_factory() as uow:
            items, total = await uow.products.list_page(
                page=query.page,
                page_size=query.page_size,
                seller_id=seller_id,
                tenant_id=query.tenant_id,
                search=query.search,
            )
        return ProductPage(
            items=items,
            page=query.page,
            page_size=query.page_size,
            total=total,
        )


class GetProductHandler(QueryHandler[GetProduct, Product]):
    def __init__(self, uow_factory: Callable[[], ProductUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: GetProduct) -> Product:
        async with self._uow_factory() as uow:
            product = await uow.products.get(ProductId(query.product_id))

        if product is None:
            raise ProductNotFoundError(str(query.product_id))
        if query.tenant_id is not None and product.tenant_id not in (
            None,
            query.tenant_id,
        ):
            # Do not leak the existence of another tenant's product.
            raise ProductNotFoundError(str(query.product_id))
        return product


class GetProductsByIdsHandler(QueryHandler[GetProductsByIds, list[Product]]):
    def __init__(self, uow_factory: Callable[[], ProductUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: GetProductsByIds) -> list[Product]:
        async with self._uow_factory() as uow:
            return await uow.products.get_many(
                [ProductId(product_id) for product_id in query.product_ids],
                query.tenant_id,
            )
