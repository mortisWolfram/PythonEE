from __future__ import annotations

from uuid import uuid4

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import OrderNotFoundError
from modules.orders.domain.repository import OrderRepository
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)
from modules.orders.infrastructure.models import OrderItemModel, OrderModel


class SQLAlchemyOrderRepository(OrderRepository):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, order: Order) -> None:
        self._session.add(_to_model(order))

    async def update(self, order: Order) -> None:
        stmt = (
            select(OrderModel)
            .where(OrderModel.id == order.id.value)
            .options(selectinload(OrderModel.items))
        )
        result = await self._session.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing is None:
            self._session.add(_to_model(order))
            return

        existing.status = order.status.value
        existing.shipped_at = order.shipped_at
        existing.delivered_at = order.delivered_at
        existing.version = order.version

        by_product = {i.product_id.value: i for i in order.items}
        for item_model in existing.items:
            domain_item = by_product.get(item_model.product_id)
            if domain_item is not None:
                item_model.shipped = domain_item.shipped

    async def get(self, id: OrderId) -> Order | None:
        stmt = (
            select(OrderModel)
            .where(OrderModel.id == id.value)
            .options(selectinload(OrderModel.items))
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_for_update(self, id: OrderId) -> Order | None:
        stmt = (
            select(OrderModel)
            .where(OrderModel.id == id.value)
            .options(selectinload(OrderModel.items))
            .with_for_update()
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        return _to_domain(row) if row is not None else None

    async def get_or_raise(self, id: OrderId) -> Order:
        order = await self.get(id)
        if order is None:
            raise OrderNotFoundError(str(id.value))
        return order

    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        customer_id: CustomerId | None = None,
        seller_id: SellerId | None = None,
        status: OrderStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Order], int]:
        filters: list[ColumnElement[bool]] = []
        if customer_id is not None:
            filters.append(OrderModel.customer_id == customer_id.value)
        if seller_id is not None:
            # EXISTS keeps an order with several matching items once in the
            # result and in the count (no JOIN duplicates).
            filters.append(
                select(OrderItemModel.id)
                .where(
                    OrderItemModel.order_id == OrderModel.id,
                    OrderItemModel.seller_id == seller_id.value,
                )
                .exists()
            )
        if status is not None:
            filters.append(OrderModel.status == status.value)
        if tenant_id is not None:
            # Tenant-scoped orders plus orders without a tenant (global).
            filters.append(
                or_(
                    OrderModel.tenant_id == tenant_id,
                    OrderModel.tenant_id.is_(None),
                )
            )

        total = (
            await self._session.execute(
                select(func.count()).select_from(OrderModel).where(*filters)
            )
        ).scalar_one()

        stmt = (
            select(OrderModel)
            .where(*filters)
            .order_by(OrderModel.created_at.desc(), OrderModel.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows], int(total)


def _to_model(order: Order) -> OrderModel:
    total = order.total_amount()
    return OrderModel(
        id=order.id.value,
        customer_id=order.customer_id.value,
        tenant_id=order.tenant_id,
        status=order.status.value,
        created_at=order.created_at,
        shipped_at=order.shipped_at,
        delivered_at=order.delivered_at,
        delivery_address=order.delivery_address.to_dict(),
        recipient=order.recipient.to_dict(),
        comment=order.comment,
        total_amount=total.amount,
        total_currency=total.currency,
        version=order.version,
        items=[
            OrderItemModel(
                id=uuid4(),
                product_id=i.product_id.value,
                seller_id=i.seller_id.value,
                name=i.name.value,
                quantity=i.quantity,
                unit_price_amount=i.unit_price.amount,
                unit_price_currency=i.unit_price.currency,
                shipped=i.shipped,
            )
            for i in order.items
        ],
    )


def _to_domain(model: OrderModel) -> Order:
    return Order(
        id=OrderId(model.id),
        customer_id=CustomerId(model.customer_id),
        items=[
            OrderItem(
                product_id=ProductId(i.product_id),
                seller_id=SellerId(i.seller_id),
                name=ProductName(i.name),
                quantity=i.quantity,
                unit_price=Money(amount=i.unit_price_amount, currency=i.unit_price_currency),
                shipped=i.shipped,
            )
            for i in model.items
        ],
        status=OrderStatus(model.status),
        created_at=model.created_at,
        delivery_address=DeliveryAddress.from_dict(model.delivery_address),
        recipient=Recipient.from_dict(model.recipient),
        comment=model.comment,
        shipped_at=model.shipped_at,
        delivered_at=model.delivered_at,
        tenant_id=model.tenant_id,
        version=model.version,
    )
