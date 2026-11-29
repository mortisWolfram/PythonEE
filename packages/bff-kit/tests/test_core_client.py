from __future__ import annotations

from uuid import UUID

import httpx
import pytest

from bff_kit.auth import Identity
from bff_kit.core_client import CoreClient
from bff_kit.errors import ProblemError


async def test_get_forwards_identity_headers() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(200, json={"items": []})

    client = CoreClient("http://core", transport=httpx.MockTransport(handler))
    identity = Identity(
        user_id=UUID("00000000-0000-4000-8000-000000000001"),
        role="customer",
        tenant_id="tenant-1",
    )

    data = await client.get("/api/v1/catalog/products", identity=identity)
    await client.close()

    assert data == {"items": []}
    assert seen["x-user-id"] == "00000000-0000-4000-8000-000000000001"
    assert seen["x-user-role"] == "customer"
    assert seen["x-tenant-id"] == "tenant-1"


async def test_core_error_maps_to_problem() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"title": "Not Found", "detail": "order not found"},
        )

    client = CoreClient("http://core", transport=httpx.MockTransport(handler))

    with pytest.raises(ProblemError) as excinfo:
        await client.get("/api/v1/orders/missing")

    await client.close()
    assert excinfo.value.status == 404
    assert excinfo.value.detail == "order not found"


async def test_timeout_maps_to_gateway_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = CoreClient(
        "http://core",
        timeout_s=0.1,
        retries=0,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ProblemError) as excinfo:
        await client.get("/api/v1/catalog/products")

    await client.close()
    assert excinfo.value.status == 504


async def test_health_uses_ready_endpoint() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"status": "ready"})

    client = CoreClient("http://core", transport=httpx.MockTransport(handler))

    assert await client.health() is True
    await client.close()
    assert paths == ["/ready"]
