"""Integration tests for the order read API (R2).

``GET /api/v1/orders`` and ``GET /api/v1/orders/{orderId}`` against a real
Postgres (testcontainer), with the read handlers wired straight into
``app.state`` (no lifespan, no Kafka) and identity forwarded through the
``X-User-Id`` / ``X-User-Role`` / ``X-Tenant-Id`` headers.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.orders.application.query_handlers import (
    GetOrderHandler,
    ListOrdersHandler,
)
from modules.orders.infrastructure.models import OrderItemModel, OrderModel
from modules.orders.infrastructure.unit_of_work import SQLAlchemyOrderUnitOfWork
from modules.orders.presentation.http import router as orders_router
from shared.http.errors import install_error_handlers

pytestmark = pytest.mark.integration

CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_CUSTOMER_ID = UUID("33333333-3333-4333-8333-333333333333")
SELLER_A = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")
SELLER_B = UUID("6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f")

TENANT_ID = "tenant-1"
FOREIGN_TENANT_ID = "tenant-2"

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}

# Exact wire key sets (see bff-openapi.yaml SellerOrder*).
SELLER_ORDER_KEYS = {
    "orderId",
    "status",
    "items",
    "createdAt",
    "shippedAt",
    "deliveredAt",
    "version",
}
SELLER_ITEM_KEYS = {"productId", "name", "quantity", "unitPrice", "shipped"}
CUSTOMER_PII_KEYS = {"customerId", "deliveryAddress", "recipient", "totalAmount"}


@dataclass(frozen=True)
class _Line:
    """One seeded order item."""

    seller_id: UUID
    product_id: UUID = field(default_factory=uuid4)
    name: str = "Widget"
    quantity: int = 1
    unit_price: str = "100.00"


def _headers(
    *,
    role: str = "customer",
    user_id: UUID | None = None,
    tenant_id: str | None = None,
) -> dict[str, str]:
    headers = {
        "X-User-Id": str(user_id or CUSTOMER_ID),
        "X-User-Role": role,
    }
    if tenant_id is not None:
        headers["X-Tenant-Id"] = tenant_id
    return headers


@pytest.fixture
def orders_app(
    session_factory: async_sessionmaker[AsyncSession],
) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    uow_factory = lambda: SQLAlchemyOrderUnitOfWork(session_factory)  # noqa: E731
    app.state.container = SimpleNamespace(
        list_orders=ListOrdersHandler(uow_factory),
        get_order=GetOrderHandler(uow_factory),
    )
    app.include_router(orders_router)
    return app


@pytest.fixture
async def client(orders_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=orders_app)
    async with AsyncClient(transport=transport, base_url="http://core") as c:
        yield c


async def _seed_order(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    items: Sequence[_Line],
    customer_id: UUID = CUSTOMER_ID,
    status: str = "created",
    tenant_id: str | None = TENANT_ID,
    created_at: datetime | None = None,
    order_id: UUID | None = None,
    version: int = 1,
    shipped_at: datetime | None = None,
    delivered_at: datetime | None = None,
) -> UUID:
    """Insert an order row directly (control over status/tenant/created_at)."""
    oid = order_id or uuid4()
    total = Decimal("0.00")
    for line in items:
        total += Decimal(line.unit_price) * line.quantity

    async with session_factory() as session:
        session.add(
            OrderModel(
                id=oid,
                customer_id=customer_id,
                tenant_id=tenant_id,
                status=status,
                created_at=created_at or datetime.now(UTC),
                delivery_address=dict(DELIVERY_ADDRESS),
                recipient=dict(RECIPIENT),
                total_amount=total,
                total_currency="RUB",
                version=version,
                shipped_at=shipped_at,
                delivered_at=delivered_at,
                items=[
                    OrderItemModel(
                        id=uuid4(),
                        product_id=line.product_id,
                        seller_id=line.seller_id,
                        name=line.name,
                        quantity=line.quantity,
                        unit_price_amount=Decimal(line.unit_price),
                        unit_price_currency="RUB",
                        shipped=False,
                    )
                    for line in items
                ],
            )
        )
        await session.commit()
    return oid


# ---------------------------------------------------------------------------
# auth / role
# ---------------------------------------------------------------------------


async def test_list_requires_identity_headers(client: AsyncClient) -> None:
    response = await client.get("/api/v1/orders")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["status"] == 401


async def test_courier_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_order(session_factory, items=[_Line(SELLER_A)])

    listing = await client.get("/api/v1/orders", headers=_headers(role="courier"))
    detail = await client.get(
        f"/api/v1/orders/{uuid4()}",
        headers=_headers(role="courier"),
    )

    assert listing.status_code == 403
    assert detail.status_code == 403


# ---------------------------------------------------------------------------
# seller list: scoping, PII, EXISTS without duplicates
# ---------------------------------------------------------------------------


async def test_seller_list_scopes_to_own_items_and_hides_customer_pii(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_order(
        session_factory,
        items=[_Line(SELLER_A), _Line(SELLER_A, name="Gadget")],
    )
    await _seed_order(session_factory, items=[_Line(SELLER_B)])
    await _seed_order(
        session_factory,
        items=[_Line(SELLER_A), _Line(SELLER_B)],
    )
    await _seed_order(
        session_factory,
        customer_id=OTHER_CUSTOMER_ID,
        items=[_Line(SELLER_A)],
    )

    response = await client.get(
        "/api/v1/orders",
        headers=_headers(role="seller", user_id=SELLER_A),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 3

    for order in body["items"]:
        # Neither PII nor the order total is exposed to sellers.
        assert CUSTOMER_PII_KEYS.isdisjoint(order)
        assert set(order) == SELLER_ORDER_KEYS
        for item in order["items"]:
            # sellerId is absent in the item too: the order was pre-filtered.
            assert set(item) == SELLER_ITEM_KEYS


async def test_seller_list_returns_shared_order_once(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    shared_product_a = uuid4()
    two_items_of_a = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A), _Line(SELLER_A, product_id=uuid4(), name="Gadget")],
    )
    shared = await _seed_order(
        session_factory,
        items=[
            _Line(SELLER_A, product_id=shared_product_a),
            _Line(SELLER_B),
        ],
    )
    only_b = await _seed_order(session_factory, items=[_Line(SELLER_B)])

    resp_a = await client.get(
        "/api/v1/orders",
        headers=_headers(role="seller", user_id=SELLER_A),
    )
    resp_b = await client.get(
        "/api/v1/orders",
        headers=_headers(role="seller", user_id=SELLER_B),
    )

    ids_a = [order["orderId"] for order in resp_a.json()["items"]]
    ids_b = [order["orderId"] for order in resp_b.json()["items"]]

    # EXISTS: an order with two items of one seller yields a single element;
    # an order of two sellers is visible to each of them exactly once.
    assert resp_a.json()["total"] == 2
    assert len(ids_a) == len(set(ids_a)) == 2
    assert set(ids_a) == {str(two_items_of_a), str(shared)}

    assert resp_b.json()["total"] == 2
    assert len(ids_b) == len(set(ids_b)) == 2
    assert set(ids_b) == {str(shared), str(only_b)}

    # Each seller sees only his own items in the shared order.
    shared_for_a = next(
        order for order in resp_a.json()["items"] if order["orderId"] == str(shared)
    )
    shared_for_b = next(
        order for order in resp_b.json()["items"] if order["orderId"] == str(shared)
    )
    assert len(shared_for_a["items"]) == 1
    assert shared_for_a["items"][0]["productId"] == str(shared_product_a)
    assert len(shared_for_b["items"]) == 1
    assert shared_for_b["items"][0]["productId"] != str(shared_product_a)


# ---------------------------------------------------------------------------
# filters / pagination
# ---------------------------------------------------------------------------


async def test_status_filters_use_wire_statuses(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_order(session_factory, items=[_Line(SELLER_A)], status="created")
    await _seed_order(session_factory, items=[_Line(SELLER_A)], status="created")
    await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        status="partially_shipped",
    )
    await _seed_order(session_factory, items=[_Line(SELLER_A)], status="shipped")
    delivered_at = datetime(2026, 12, 4, 10, 15, tzinfo=UTC)
    await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        status="delivered",
        delivered_at=delivered_at,
    )

    headers = _headers()

    new_page = await client.get("/api/v1/orders", params={"status": "new"}, headers=headers)
    partial_page = await client.get(
        "/api/v1/orders",
        params={"status": "partially_shipped"},
        headers=headers,
    )
    shipped_page = await client.get(
        "/api/v1/orders",
        params={"status": "shipped"},
        headers=headers,
    )
    delivered_page = await client.get(
        "/api/v1/orders",
        params={"status": "delivered"},
        headers=headers,
    )

    assert new_page.status_code == 200
    assert new_page.json()["total"] == 2
    assert {order["status"] for order in new_page.json()["items"]} == {"new"}

    assert partial_page.json()["total"] == 1
    assert partial_page.json()["items"][0]["status"] == "partially_shipped"

    assert shipped_page.json()["total"] == 1
    assert shipped_page.json()["items"][0]["status"] == "shipped"

    # ``delivered`` is a real status filter now.
    assert delivered_page.status_code == 200
    assert delivered_page.json()["total"] == 1
    (delivered_order,) = delivered_page.json()["items"]
    assert delivered_order["status"] == "delivered"
    assert datetime.fromisoformat(
        delivered_order["deliveredAt"].replace("Z", "+00:00")
    ) == delivered_at


async def test_pagination_and_ordering(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    seeded: list[UUID] = []
    for i in range(5):
        seeded.append(
            await _seed_order(
                session_factory,
                items=[_Line(SELLER_A)],
                created_at=base + timedelta(days=i),
            )
        )
    expected_order = list(reversed(seeded))  # created_at DESC

    first = await client.get(
        "/api/v1/orders",
        params={"page": 1, "pageSize": 2},
        headers=_headers(),
    )
    last = await client.get(
        "/api/v1/orders",
        params={"page": 3, "pageSize": 2},
        headers=_headers(),
    )

    assert first.status_code == 200
    body_first = first.json()
    assert body_first["page"] == 1
    assert body_first["pageSize"] == 2
    # ``total`` is the full number of orders, not the page size.
    assert body_first["total"] == 5
    assert [order["orderId"] for order in body_first["items"]] == [
        str(oid) for oid in expected_order[:2]
    ]

    body_last = last.json()
    assert body_last["page"] == 3
    assert body_last["total"] == 5
    assert [order["orderId"] for order in body_last["items"]] == [
        str(oid) for oid in expected_order[4:]
    ]


async def test_invalid_query_parameters_return_problem_400(
    client: AsyncClient,
) -> None:
    for params in ({"page": 0}, {"pageSize": 0}, {"pageSize": 101}, {"status": "bogus"}):
        response = await client.get(
            "/api/v1/orders",
            params=params,
            headers=_headers(),
        )
        assert response.status_code == 400, params
        assert response.headers["content-type"].startswith("application/problem+json")


# ---------------------------------------------------------------------------
# GET /api/v1/orders/{orderId}
# ---------------------------------------------------------------------------


async def test_get_order_seller_sees_only_own_items(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    own_product = uuid4()
    order_id = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A, product_id=own_product), _Line(SELLER_B)],
    )

    response = await client.get(
        f"/api/v1/orders/{order_id}",
        headers=_headers(role="seller", user_id=SELLER_A),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["orderId"] == str(order_id)
    assert set(body) == SELLER_ORDER_KEYS
    assert CUSTOMER_PII_KEYS.isdisjoint(body)
    assert len(body["items"]) == 1
    assert body["items"][0]["productId"] == str(own_product)
    assert set(body["items"][0]) == SELLER_ITEM_KEYS


async def test_get_order_seller_without_items_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    response = await client.get(
        f"/api/v1/orders/{order_id}",
        headers=_headers(role="seller", user_id=SELLER_B),
    )

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_get_order_unknown_returns_problem_404(
    client: AsyncClient,
) -> None:
    response = await client.get(
        f"/api/v1/orders/{uuid4()}",
        headers=_headers(),
    )

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["title"] == "Not Found"


async def test_get_order_customer_sees_full_order_with_pii(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A, quantity=2, unit_price="100.00")],
    )

    response = await client.get(
        f"/api/v1/orders/{order_id}",
        headers=_headers(),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["orderId"] == str(order_id)
    assert body["customerId"] == str(CUSTOMER_ID)
    assert body["status"] == "new"
    assert body["version"] == 1
    assert body["totalAmount"] == {"amount": "200.00", "currency": "RUB"}
    assert body["deliveryAddress"] == DELIVERY_ADDRESS
    assert body["recipient"] == RECIPIENT
    # The owning seller is present on the line item.
    assert set(body["items"][0]) == {
        "productId",
        "sellerId",
        "name",
        "quantity",
        "unitPrice",
        "shipped",
    }


async def test_get_order_other_customer_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    response = await client.get(
        f"/api/v1/orders/{order_id}",
        headers=_headers(user_id=OTHER_CUSTOMER_ID),
    )

    assert response.status_code == 403


# ---------------------------------------------------------------------------
# GET /api/v1/orders/{orderId}/status
# ---------------------------------------------------------------------------

STATUS_KEYS = {"orderId", "status", "version", "changedAt"}


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def test_get_order_status_returns_snapshot(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created_at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    order_id = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        created_at=created_at,
        version=2,
    )

    response = await client.get(
        f"/api/v1/orders/{order_id}/status",
        headers=_headers(),
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == STATUS_KEYS
    assert body["orderId"] == str(order_id)
    assert body["status"] == "new"
    assert body["version"] == 2
    assert _parse_datetime(body["changedAt"]) == created_at


@pytest.mark.parametrize(
    ("db_status", "wire_status", "has_shipped", "has_delivered", "changed_at_from"),
    [
        ("partially_shipped", "partially_shipped", False, False, "created_at"),
        ("shipped", "shipped", True, False, "shipped_at"),
        ("delivered", "delivered", True, True, "delivered_at"),
    ],
)
async def test_get_order_status_reports_status_and_changed_at(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    db_status: str,
    wire_status: str,
    has_shipped: bool,
    has_delivered: bool,
    changed_at_from: str,
) -> None:
    created_at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    shipped_ts = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    delivered_ts = datetime(2026, 12, 3, 11, 0, tzinfo=UTC)
    timestamps = {
        "created_at": created_at,
        "shipped_at": shipped_ts,
        "delivered_at": delivered_ts,
    }
    order_id = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        status=db_status,
        created_at=created_at,
        version=3,
        shipped_at=shipped_ts if has_shipped else None,
        delivered_at=delivered_ts if has_delivered else None,
    )

    response = await client.get(
        f"/api/v1/orders/{order_id}/status",
        headers=_headers(),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == wire_status
    assert body["version"] == 3
    assert _parse_datetime(body["changedAt"]) == timestamps[changed_at_from]


async def test_get_order_status_foreign_customer_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    response = await client.get(
        f"/api/v1/orders/{order_id}/status",
        headers=_headers(user_id=OTHER_CUSTOMER_ID),
    )

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_get_order_status_seller_without_items_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    response = await client.get(
        f"/api/v1/orders/{order_id}/status",
        headers=_headers(role="seller", user_id=SELLER_B),
    )

    assert response.status_code == 403


async def test_get_order_status_courier_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    response = await client.get(
        f"/api/v1/orders/{order_id}/status",
        headers=_headers(role="courier"),
    )

    assert response.status_code == 403


async def test_get_order_status_unknown_returns_problem_404(
    client: AsyncClient,
) -> None:
    response = await client.get(
        f"/api/v1/orders/{uuid4()}/status",
        headers=_headers(),
    )

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["title"] == "Not Found"


# ---------------------------------------------------------------------------
# tenant scoping
# ---------------------------------------------------------------------------


async def test_tenant_scoping_in_list_and_get(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    own = await _seed_order(session_factory, items=[_Line(SELLER_A)])
    foreign = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        tenant_id=FOREIGN_TENANT_ID,
    )
    global_order = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        tenant_id=None,
    )
    headers = _headers(role="seller", user_id=SELLER_A, tenant_id=TENANT_ID)

    listing = await client.get("/api/v1/orders", headers=headers)
    hidden_detail = await client.get(f"/api/v1/orders/{foreign}", headers=headers)
    global_detail = await client.get(f"/api/v1/orders/{global_order}", headers=headers)

    assert listing.status_code == 200
    # list_page semantics: own-tenant orders + tenant-less (global) orders.
    assert listing.json()["total"] == 2
    assert {order["orderId"] for order in listing.json()["items"]} == {
        str(own),
        str(global_order),
    }

    # The existence of another tenant's order is not leaked (404, not 403).
    assert hidden_detail.status_code == 404
    # A tenant-less order is visible to any tenant.
    assert global_detail.status_code == 200


async def test_tenant_less_caller_sees_every_tenant(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Documented semantics: without ``X-Tenant-Id`` no tenant filter is
    applied in either ``list_page`` or ``get`` — the caller sees the orders
    of every tenant (including foreign ones)."""
    own = await _seed_order(session_factory, items=[_Line(SELLER_A)])
    foreign = await _seed_order(
        session_factory,
        items=[_Line(SELLER_A)],
        tenant_id=FOREIGN_TENANT_ID,
    )
    headers = _headers(role="seller", user_id=SELLER_A)  # no X-Tenant-Id

    listing = await client.get("/api/v1/orders", headers=headers)
    detail = await client.get(f"/api/v1/orders/{foreign}", headers=headers)

    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    assert {order["orderId"] for order in listing.json()["items"]} == {
        str(own),
        str(foreign),
    }
    assert detail.status_code == 200


# ---------------------------------------------------------------------------
# F6: scope filters from the query string
# ---------------------------------------------------------------------------


async def test_foreign_scope_filter_returns_403(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """``?sellerId=`` / ``?customerId=`` with a foreign id -> 403.

    Verifies that the HTTP layer (``presentation/http.py::list_orders``)
    rejects a foreign scope parameter with 403 *before* the request
    reaches ``ListOrdersHandler`` — the effective filter still comes from
    the identity headers only, so a mismatched query parameter is a pure
    authorization error, not a repository filter.
    """
    await _seed_order(session_factory, items=[_Line(SELLER_A)])

    seller_response = await client.get(
        "/api/v1/orders",
        params={"sellerId": str(uuid4())},
        headers=_headers(role="seller", user_id=SELLER_A),
    )
    customer_response = await client.get(
        "/api/v1/orders",
        params={"customerId": str(uuid4())},
        headers=_headers(),
    )

    assert seller_response.status_code == 403, (
        "foreign sellerId must be rejected by the HTTP layer with 403"
    )
    assert customer_response.status_code == 403, (
        "foreign customerId must be rejected by the HTTP layer with 403"
    )


async def test_matching_scope_filter_returns_200(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = await _seed_order(session_factory, items=[_Line(SELLER_A)])

    seller_response = await client.get(
        "/api/v1/orders",
        params={"sellerId": str(SELLER_A)},
        headers=_headers(role="seller", user_id=SELLER_A),
    )
    customer_response = await client.get(
        "/api/v1/orders",
        params={"customerId": str(CUSTOMER_ID)},
        headers=_headers(),
    )
    seller_detail = await client.get(
        f"/api/v1/orders/{order_id}",
        params={"sellerId": str(SELLER_A)},
        headers=_headers(role="seller", user_id=SELLER_A),
    )

    assert seller_response.status_code == 200
    assert seller_response.json()["total"] == 1
    assert customer_response.status_code == 200
    assert customer_response.json()["total"] == 1
    assert seller_detail.status_code == 200
