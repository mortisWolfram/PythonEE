"""Integration tests for the delivery read API (``/api/v1/deliveries``).

The read handlers are wired straight into ``app.state.container`` (no
lifespan, no Kafka); identity is forwarded through the trusted
``X-User-Id`` / ``X-User-Role`` / ``X-Tenant-Id`` headers.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.delivery.application.query_handlers import (
    GetDeliveryHandler,
    ListDeliveriesHandler,
)
from modules.delivery.infrastructure.models import DeliveryModel
from modules.delivery.infrastructure.unit_of_work import (
    SQLAlchemyDeliveryUnitOfWork,
)
from modules.delivery.presentation.http import router as deliveries_router
from shared.http.errors import install_error_handlers

pytestmark = pytest.mark.integration

COURIER_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
COURIER_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
TENANT_ID = "tenant-1"
FOREIGN_TENANT_ID = "tenant-2"
BASE = datetime(2026, 1, 1, tzinfo=UTC)

ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}

DELIVERY_KEYS = {
    "deliveryId",
    "orderId",
    "courierId",
    "status",
    "address",
    "recipient",
    "orderSummary",
    "assignedAt",
    "deliveredAt",
    "version",
}
ORDER_SUMMARY_KEYS = {"itemsCount", "items"}
ITEM_KEYS = {"productId", "name", "quantity"}
ADDRESS_KEYS = {"country", "city", "street", "building", "apartment", "postalCode"}
RECIPIENT_KEYS = {"name", "phone"}


def _headers(
    *,
    role: str = "courier",
    user_id: UUID = COURIER_A,
    tenant_id: str | None = TENANT_ID,
) -> dict[str, str]:
    headers = {"X-User-Id": str(user_id), "X-User-Role": role}
    if tenant_id is not None:
        headers["X-Tenant-Id"] = tenant_id
    return headers


@pytest.fixture
def deliveries_app(
    session_factory: async_sessionmaker[AsyncSession],
) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    uow_factory = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)  # noqa: E731
    app.state.container = SimpleNamespace(
        list_deliveries=ListDeliveriesHandler(uow_factory),
        get_delivery=GetDeliveryHandler(uow_factory),
    )
    app.include_router(deliveries_router)
    return app


@pytest.fixture
async def client(deliveries_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=deliveries_app)
    async with AsyncClient(transport=transport, base_url="http://core") as c:
        yield c


async def _seed_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    courier_id: UUID | None = COURIER_A,
    status: str = "assigned",
    tenant_id: str | None = TENANT_ID,
    created_at: datetime = BASE,
    delivery_id: UUID | None = None,
    order_id: UUID | None = None,
    version: int = 2,
) -> UUID:
    """Insert a delivery row directly (control over status/tenant/created_at)."""
    did = delivery_id or uuid4()
    async with session_factory() as session:
        session.add(
            DeliveryModel(
                id=did,
                order_id=order_id or uuid4(),
                tenant_id=tenant_id,
                courier_id=courier_id,
                status=status,
                address=dict(ADDRESS),
                recipient=dict(RECIPIENT),
                items=[
                    {"productId": str(uuid4()), "name": "Widget", "quantity": 2},
                    {"productId": str(uuid4()), "name": "Gadget", "quantity": 1},
                ],
                assignment_mode="manual" if courier_id is not None else None,
                assigned_by=None,
                created_at=created_at,
                assigned_at=created_at if courier_id is not None else None,
                picked_up_at=None,
                delivered_at=(
                    created_at + timedelta(minutes=5)
                    if status == "delivered"
                    else None
                ),
                version=version,
            )
        )
        await session.commit()
    return did


# ---------------------------------------------------------------------------
# auth / role
# ---------------------------------------------------------------------------


async def test_missing_identity_is_401(client: AsyncClient) -> None:
    listing = await client.get("/api/v1/deliveries")
    detail = await client.get(f"/api/v1/deliveries/{uuid4()}")

    assert listing.status_code == 401
    assert detail.status_code == 401
    assert listing.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize("role", ["customer", "seller"])
async def test_non_courier_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    role: str,
) -> None:
    delivery_id = await _seed_delivery(session_factory)

    listing = await client.get(
        "/api/v1/deliveries", headers=_headers(role=role)
    )
    detail = await client.get(
        f"/api/v1/deliveries/{delivery_id}", headers=_headers(role=role)
    )

    assert listing.status_code == 403
    assert detail.status_code == 403


async def test_foreign_courier_id_filter_is_forbidden(
    client: AsyncClient,
) -> None:
    response = await client.get(
        "/api/v1/deliveries",
        params={"courierId": str(COURIER_B)},
        headers=_headers(user_id=COURIER_A),
    )

    assert response.status_code == 403


async def test_matching_courier_id_filter_returns_200(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(session_factory, courier_id=COURIER_A)

    response = await client.get(
        "/api/v1/deliveries",
        params={"courierId": str(COURIER_A)},
        headers=_headers(user_id=COURIER_A),
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


async def test_list_returns_only_own_deliveries(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    own = await _seed_delivery(session_factory, courier_id=COURIER_A)
    await _seed_delivery(session_factory, courier_id=COURIER_B)

    response = await client.get(
        "/api/v1/deliveries", headers=_headers(user_id=COURIER_A)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert [item["deliveryId"] for item in body["items"]] == [str(own)]


async def test_list_wire_shape(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(session_factory, status="assigned")

    body = (
        await client.get("/api/v1/deliveries", headers=_headers())
    ).json()

    assert set(body) == {"items", "page", "pageSize", "total"}
    (delivery,) = body["items"]
    assert set(delivery) == DELIVERY_KEYS
    assert set(delivery["address"]) == ADDRESS_KEYS
    assert set(delivery["recipient"]) == RECIPIENT_KEYS
    assert set(delivery["orderSummary"]) == ORDER_SUMMARY_KEYS
    assert delivery["orderSummary"]["itemsCount"] == 2
    assert all(
        set(item) == ITEM_KEYS for item in delivery["orderSummary"]["items"]
    )
    assert delivery["courierId"] == str(COURIER_A)
    assert delivery["status"] == "assigned"


async def test_list_status_filter_uses_wire_values(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(session_factory, status="assigned")
    await _seed_delivery(session_factory, status="delivered")

    assigned = await client.get(
        "/api/v1/deliveries",
        params={"status": "assigned"},
        headers=_headers(),
    )
    delivered = await client.get(
        "/api/v1/deliveries",
        params={"status": "delivered"},
        headers=_headers(),
    )

    assert assigned.json()["total"] == 1
    assert assigned.json()["items"][0]["status"] == "assigned"
    assert delivered.json()["total"] == 1
    assert delivered.json()["items"][0]["status"] == "delivered"


async def test_list_orders_by_created_at_desc_and_paginates(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded: list[UUID] = []
    for i in range(5):
        seeded.append(
            await _seed_delivery(
                session_factory, created_at=BASE + timedelta(days=i)
            )
        )
    expected = list(reversed(seeded))

    first = await client.get(
        "/api/v1/deliveries",
        params={"page": 1, "pageSize": 2},
        headers=_headers(),
    )
    third = await client.get(
        "/api/v1/deliveries",
        params={"page": 3, "pageSize": 2},
        headers=_headers(),
    )

    body_first = first.json()
    assert body_first["page"] == 1
    assert body_first["pageSize"] == 2
    assert body_first["total"] == 5
    assert [item["deliveryId"] for item in body_first["items"]] == [
        str(did) for did in expected[:2]
    ]

    body_third = third.json()
    assert body_third["page"] == 3
    assert body_third["total"] == 5
    assert [item["deliveryId"] for item in body_third["items"]] == [
        str(expected[4])
    ]


async def test_list_tenant_scoping(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    own = await _seed_delivery(session_factory, tenant_id=TENANT_ID)
    global_delivery = await _seed_delivery(session_factory, tenant_id=None)
    await _seed_delivery(session_factory, tenant_id=FOREIGN_TENANT_ID)

    response = await client.get(
        "/api/v1/deliveries", headers=_headers(tenant_id=TENANT_ID)
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert {item["deliveryId"] for item in body["items"]} == {
        str(own),
        str(global_delivery),
    }


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"pageSize": 0},
        {"pageSize": 101},
        {"status": "bogus"},
    ],
)
async def test_invalid_query_parameters_return_400(
    client: AsyncClient, params: dict[str, object]
) -> None:
    response = await client.get(
        "/api/v1/deliveries", params=params, headers=_headers()
    )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/problem+json")


# ---------------------------------------------------------------------------
# get
# ---------------------------------------------------------------------------


async def test_get_own_delivery_wire_shape(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = uuid4()
    delivery_id = await _seed_delivery(
        session_factory, order_id=order_id, status="delivered"
    )

    response = await client.get(
        f"/api/v1/deliveries/{delivery_id}", headers=_headers()
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == DELIVERY_KEYS
    assert body["deliveryId"] == str(delivery_id)
    assert body["orderId"] == str(order_id)
    assert body["courierId"] == str(COURIER_A)
    assert body["status"] == "delivered"
    assert body["deliveredAt"] is not None
    assert body["version"] == 2


async def test_get_other_courier_delivery_is_forbidden(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(session_factory, courier_id=COURIER_B)

    response = await client.get(
        f"/api/v1/deliveries/{delivery_id}", headers=_headers(user_id=COURIER_A)
    )

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_get_unknown_returns_problem_404(client: AsyncClient) -> None:
    response = await client.get(
        f"/api/v1/deliveries/{uuid4()}", headers=_headers()
    )

    assert response.status_code == 404
    assert response.json()["title"] == "Not Found"


async def test_get_foreign_tenant_is_hidden_as_404(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(
        session_factory, tenant_id=FOREIGN_TENANT_ID
    )

    response = await client.get(
        f"/api/v1/deliveries/{delivery_id}", headers=_headers()
    )

    assert response.status_code == 404


async def test_get_tenant_less_delivery_is_visible(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(session_factory, tenant_id=None)

    response = await client.get(
        f"/api/v1/deliveries/{delivery_id}", headers=_headers()
    )

    assert response.status_code == 200
    assert response.json()["deliveryId"] == str(delivery_id)
