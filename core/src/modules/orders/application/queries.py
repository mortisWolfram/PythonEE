from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from modules.orders.domain.entities import Order
from shared.application.query import Query

Role = Literal["customer", "seller", "courier"]


@dataclass(frozen=True)
class OrderActor:
    """Caller identity for order read queries.

    The customer/seller id is taken from ``user_id``; the role decides which
    fields become visible. Courier access is rejected by the handlers.
    """

    role: Role
    user_id: UUID
    tenant_id: str | None = None


@dataclass(frozen=True)
class ListOrders(Query):
    """Read-side request: paginated order list, scoped by the actor's role."""

    actor: OrderActor
    page: int = 1
    page_size: int = 20
    customer_id: UUID | None = None
    seller_id: UUID | None = None
    status: str | None = None


@dataclass(frozen=True)
class GetOrder(Query):
    """Read-side request: one order visible to the actor."""

    actor: OrderActor
    order_id: UUID


@dataclass(frozen=True)
class OrderPage:
    """Application read model: one page of orders plus the total count."""

    items: list[Order]
    page: int
    page_size: int
    total: int
