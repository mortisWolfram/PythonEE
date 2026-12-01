from __future__ import annotations

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from bff_kit.app import create_app
from bff_kit.auth import Identity, get_identity, require_capability
from bff_kit.manifest import ClientManifest, KafkaConfig


def _manifest() -> ClientManifest:
    return ClientManifest(
        name="customer",
        version="0.1.0",
        role="customer",
        capabilities=["orders.order.create"],
        kafka=KafkaConfig(produces=[], subscribes=[], replies=[]),
    )


def test_identity_requires_headers() -> None:
    app = create_app(manifest=_manifest())

    @app.get("/whoami")
    async def whoami(identity: Identity = Depends(get_identity)) -> dict[str, str]:
        return {"role": identity.role}

    with TestClient(app) as client:
        response = client.get("/whoami")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["title"] == "Unauthorized"


def test_identity_rejects_wrong_role() -> None:
    app = create_app(manifest=_manifest())

    @app.get("/whoami")
    async def whoami(identity: Identity = Depends(get_identity)) -> dict[str, str]:
        return {"role": identity.role}

    with TestClient(app) as client:
        response = client.get(
            "/whoami",
            headers={"X-User-Id": "00000000-0000-4000-8000-000000000001", "X-User-Role": "seller"},
        )

    assert response.status_code == 403


def test_capability_guard() -> None:
    app = create_app(manifest=_manifest())

    @app.post("/orders")
    async def create_order(
        identity: Identity = Depends(require_capability("orders.order.create")),
    ) -> dict[str, str]:
        return {"user": str(identity.user_id)}

    with TestClient(app) as client:
        response = client.post(
            "/orders",
            headers={
                "X-User-Id": "00000000-0000-4000-8000-000000000001",
                "X-User-Role": "customer",
            },
        )

    assert response.status_code == 200
    assert response.json()["user"] == "00000000-0000-4000-8000-000000000001"


def _tenant_app():
    app = create_app(manifest=_manifest())

    @app.get("/tenant")
    async def tenant(identity: Identity = Depends(get_identity)) -> dict[str, str | None]:
        return {"tenant": identity.tenant_id}

    return app


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("", None),
        ("   ", None),
        (" tenant-1 ", "tenant-1"),
        (None, None),
    ],
)
def test_identity_normalizes_tenant_header(
    header: str | None, expected: str | None
) -> None:
    headers = {
        "X-User-Id": "00000000-0000-4000-8000-000000000001",
        "X-User-Role": "customer",
    }
    if header is not None:
        headers["X-Tenant-Id"] = header

    with TestClient(_tenant_app()) as client:
        response = client.get("/tenant", headers=headers)

    assert response.status_code == 200
    assert response.json()["tenant"] == expected


def test_identity_rejects_invalid_user_id() -> None:
    app = create_app(manifest=_manifest())

    @app.get("/whoami")
    async def whoami(identity: Identity = Depends(get_identity)) -> dict[str, str]:
        return {"role": identity.role}

    with TestClient(app) as client:
        response = client.get(
            "/whoami",
            headers={"X-User-Id": "not-a-uuid", "X-User-Role": "customer"},
        )

    assert response.status_code == 401


def test_identity_rejects_unknown_role() -> None:
    app = create_app(manifest=_manifest())

    @app.get("/whoami")
    async def whoami(identity: Identity = Depends(get_identity)) -> dict[str, str]:
        return {"role": identity.role}

    with TestClient(app) as client:
        response = client.get(
            "/whoami",
            headers={
                "X-User-Id": "00000000-0000-4000-8000-000000000001",
                "X-User-Role": "admin",
            },
        )

    assert response.status_code == 401
