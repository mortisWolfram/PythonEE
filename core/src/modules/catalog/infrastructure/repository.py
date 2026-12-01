from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.catalog.domain.entities import Product
from modules.catalog.domain.exceptions import ProductNotFoundError
from modules.catalog.domain.repository import ProductRepository
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.infrastructure.models import ProductModel


class SQLAlchemyProductRepository(ProductRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, product: Product) -> None:
        self._session.add(_to_model(product))

    async def get(self, id: ProductId) -> Product | None:
        stmt = select(ProductModel).where(ProductModel.id == id.value)
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_or_raise(self, id: ProductId) -> Product:
        product = await self.get(id)
        if product is None:
            raise ProductNotFoundError(str(id.value))
        return product

    async def get_many(
        self,
        ids: Sequence[ProductId],
        tenant_id: str | None = None,
    ) -> list[Product]:
        if not ids:
            return []

        filters: list[ColumnElement[bool]] = [
            ProductModel.id.in_([product_id.value for product_id in ids])
        ]
        if tenant_id is not None:
            # Tenant-scoped products plus products without a tenant (global).
            filters.append(
                or_(
                    ProductModel.tenant_id == tenant_id,
                    ProductModel.tenant_id.is_(None),
                )
            )

        stmt = select(ProductModel).where(*filters)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows]

    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        seller_id: SellerId | None = None,
        tenant_id: str | None = None,
        search: str | None = None,
    ) -> tuple[list[Product], int]:
        filters = []
        if seller_id is not None:
            filters.append(ProductModel.seller_id == seller_id.value)
        if tenant_id is not None:
            # Tenant-scoped products plus products without a tenant (global).
            filters.append(
                or_(
                    ProductModel.tenant_id == tenant_id,
                    ProductModel.tenant_id.is_(None),
                )
            )
        term = search.strip() if search else ""
        if term:
            filters.append(
                ProductModel.name.ilike(f"%{_escape_like(term)}%", escape="\\")
            )

        total = (
            await self._session.execute(
                select(func.count()).select_from(ProductModel).where(*filters)
            )
        ).scalar_one()

        stmt = (
            select(ProductModel)
            .where(*filters)
            .order_by(ProductModel.created_at.desc(), ProductModel.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows], int(total)


def _escape_like(value: str) -> str:
    """Escape ``%``/``_`` so a user query is a literal substring search."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_model(product: Product) -> ProductModel:
    return ProductModel(
        id=product.id.value,
        seller_id=product.seller_id.value,
        tenant_id=product.tenant_id,
        name=product.name.value,
        price_amount=product.price.amount,
        price_currency=product.price.currency,
        quantity=product.quantity,
    )


def _to_domain(model: ProductModel) -> Product:
    return Product(
        id=ProductId(model.id),
        seller_id=SellerId(model.seller_id),
        name=ProductName(model.name),
        price=Money(model.price_amount, model.price_currency),
        quantity=model.quantity,
        tenant_id=model.tenant_id,
    )
