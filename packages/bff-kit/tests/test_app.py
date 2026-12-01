from __future__ import annotations

from fastapi.testclient import TestClient

from bff_kit.app import create_app
from bff_kit.errors import ProblemError
from bff_kit.manifest import ClientManifest, KafkaConfig


def _manifest() -> ClientManifest:
    return ClientManifest(
        name="customer",
        version="0.1.0",
        role="customer",
        capabilities=["orders.order.create"],
        kafka=KafkaConfig(produces=[], subscribes=[], replies=[]),
    )


def test_health() -> None:
    app = create_app(manifest=_manifest())

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_problem_error_and_request_id() -> None:
    app = create_app(manifest=_manifest())

    @app.get("/boom")
    async def boom() -> None:
        raise ProblemError(403, "Forbidden", detail="nope")

    with TestClient(app) as client:
        response = client.get("/boom", headers={"X-Request-Id": "req-123"})

    assert response.status_code == 403
    assert response.headers["X-Request-Id"] == "req-123"
    body = response.json()
    assert body["status"] == 403
    assert body["title"] == "Forbidden"
    assert body["detail"] == "nope"
    assert body["traceId"] == "req-123"
