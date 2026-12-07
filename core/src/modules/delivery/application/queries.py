from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from modules.delivery.domain.entities import Delivery
from shared.application.query import Query

Role = Literal["customer", "seller", "courier"]


@dataclass(frozen=True)
class DeliveryActor:
    """Caller identity for delivery read queries.

    Only the ``courier`` role is allowed; the effective filter comes from
    ``user_id``, never from the query input.
    """

    role: Role
    user_id: UUID
    tenant_id: str | None = None


@dataclass(frozen=True)
class ListDeliveries(Query):
    actor: DeliveryActor
    page: int = 1
    page_size: int = 20
    status: str | None = None


@dataclass(frozen=True)
class GetDelivery(Query):
    actor: DeliveryActor
    delivery_id: UUID


@dataclass(frozen=True)
class DeliveryPage:
    items: list[Delivery]
    page: int
    page_size: int
    total: int
