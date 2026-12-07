"""Tests for the SSE order-status stream.

``httpx.ASGITransport`` buffers a response until the ASGI app finishes, so an
infinite SSE stream cannot be consumed through it. Endpoint-level tests cover
everything that happens *before* the stream starts (auth, upstream errors,
headers); the generator itself is exercised directly.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from _support import (
    HEADERS,
    ORDER_ID,
    TENANT_ID,
    FakeCore,
    client,
    make_app,
    status_body,
)

import customer_bff.orders as orders_module
from bff_kit import ProblemError
from customer_bff.realtime import OrderStatusHub
from customer_bff.schemas import OrderStatusEvent, OrderStatusSnapshot

KEY = (TENANT_ID, str(ORDER_ID))


def _snapshot(*, version: int = 3, status: str = "shipped") -> OrderStatusSnapshot:
    return OrderStatusSnapshot(
        orderId=str(ORDER_ID),
        status=status,
        version=version,
        changedAt="2026-01-02T00:00:00Z",
    )


def _frame(
    *,
    version: int = 4,
    status: str = "delivered",
    from_status: str = "shipped",
) -> OrderStatusEvent:
    return OrderStatusEvent(
        orderId=str(ORDER_ID),
        status=status,
        fromStatus=from_status,
        changedAt="2026-01-03T00:00:00Z",
        version=version,
    )


def _parse_frame(chunk: str) -> tuple[str, str, dict[str, Any]]:
    lines = chunk.splitlines()
    event = lines[0].removeprefix("event: ")
    frame_id = lines[1].removeprefix("id: ")
    data = json.loads(lines[2].removeprefix("data: "))
    return event, frame_id, data


def _generator(
    hub: OrderStatusHub,
    *,
    snapshot: OrderStatusSnapshot | None = None,
    last_event_id: int | None = None,
    heartbeat_s: float = 15.0,
) -> Any:
    return orders_module._status_stream(
        hub,
        order_id=ORDER_ID,
        tenant_id=TENANT_ID,
        snapshot=snapshot or _snapshot(),
        last_event_id=last_event_id,
        heartbeat_s=heartbeat_s,
    )


# --- generator ---------------------------------------------------------------


async def test_stream_starts_with_snapshot_frame() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub)
    try:
        chunk = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    event, frame_id, data = _parse_frame(chunk)
    assert event == "status"
    assert frame_id == "3"
    assert data == {
        "orderId": str(ORDER_ID),
        "status": "shipped",
        "changedAt": "2026-01-02T00:00:00Z",
        "version": 3,
    }
    assert "fromStatus" not in data


async def test_stream_delivers_live_frames_after_snapshot() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub)
    try:
        snapshot_chunk = await asyncio.wait_for(anext(gen), 1)
        assert _parse_frame(snapshot_chunk)[1] == "3"

        hub.publish(KEY, _frame(version=4))
        chunk = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    event, frame_id, data = _parse_frame(chunk)
    assert event == "status"
    assert frame_id == "4"
    assert data["status"] == "delivered"
    assert data["fromStatus"] == "shipped"
    assert data["version"] == 4


async def test_stream_skips_snapshot_when_last_event_id_is_current() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub, last_event_id=3, heartbeat_s=0.01)
    try:
        # No snapshot: the first thing the client sees is a heartbeat.
        first = await asyncio.wait_for(anext(gen), 1)
        assert first == ": ping\n\n"

        hub.publish(KEY, _frame(version=4))
        chunk = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    assert _parse_frame(chunk)[1] == "4"


async def test_stream_sends_snapshot_when_last_event_id_is_behind() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub, last_event_id=2)
    try:
        chunk = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    assert _parse_frame(chunk)[1] == "3"


async def test_stream_filters_stale_versions() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub, heartbeat_s=0.01)
    try:
        await asyncio.wait_for(anext(gen), 1)  # snapshot (version 3)

        hub.publish(KEY, _frame(version=3))  # stale: equal to ``sent``
        stale_or_ping = await asyncio.wait_for(anext(gen), 1)
        assert stale_or_ping == ": ping\n\n"

        hub.publish(KEY, _frame(version=5))
        chunk = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    assert _parse_frame(chunk)[1] == "5"


async def test_stream_emits_heartbeat_on_timeout() -> None:
    hub = OrderStatusHub()
    gen = _generator(hub, heartbeat_s=0.01)
    try:
        await asyncio.wait_for(anext(gen), 1)  # snapshot
        ping = await asyncio.wait_for(anext(gen), 1)
    finally:
        await gen.aclose()

    assert ping == ": ping\n\n"


# --- endpoint ----------------------------------------------------------------


async def test_stream_endpoint_requires_identity() -> None:
    core = FakeCore(status=status_body())
    app = make_app(core=core, hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(f"/customer/orders/{ORDER_ID}/stream")

    assert response.status_code == 401
    assert core.calls == []


async def test_stream_endpoint_rejects_wrong_role() -> None:
    core = FakeCore(status=status_body())
    app = make_app(core=core, hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream",
            headers={**HEADERS, "X-User-Role": "courier"},
        )

    assert response.status_code == 403
    assert core.calls == []


async def test_stream_endpoint_requires_hub() -> None:
    core = FakeCore(status=status_body())
    app = make_app(core=core, hub=None)

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream", headers=HEADERS
        )

    assert response.status_code == 503
    assert core.calls == []


@pytest.mark.parametrize(
    ("upstream_status", "expected_status"),
    [(403, 403), (404, 404), (500, 503), (504, 504), (401, 502)],
)
async def test_stream_core_errors_are_json_before_the_stream(
    upstream_status: int, expected_status: int
) -> None:
    core = FakeCore(
        error=ProblemError(upstream_status, "Upstream error", detail="core failed")
    )
    app = make_app(core=core, hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream", headers=HEADERS
        )

    assert response.status_code == expected_status
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_stream_malformed_snapshot_is_bad_gateway() -> None:
    core = FakeCore(status={"orderId": str(ORDER_ID)})
    app = make_app(core=core, hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream", headers=HEADERS
        )

    assert response.status_code == 502


async def test_stream_endpoint_fetches_snapshot_and_sets_sse_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def finite_stream(*args: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        yield "event: status\nid: 3\ndata: {}\n\n"

    monkeypatch.setattr(orders_module, "_status_stream", finite_stream)
    core = FakeCore(status=status_body())
    app = make_app(core=core, hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream",
            headers={**HEADERS, "Last-Event-ID": "5", "X-Request-Id": "req-9"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text == "event: status\nid: 3\ndata: {}\n\n"

    (call,) = core.calls
    assert call["path"] == f"/api/v1/orders/{ORDER_ID}/status"
    assert call["request_id"] == "req-9"
    assert captured["last_event_id"] == 5
    assert captured["snapshot"].version == 3


@pytest.mark.parametrize("raw_last_event_id", ["abc", "0", "-1", ""])
async def test_stream_ignores_invalid_last_event_id(
    monkeypatch: pytest.MonkeyPatch, raw_last_event_id: str
) -> None:
    captured: dict[str, Any] = {}

    async def finite_stream(*args: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        yield ": ping\n\n"

    monkeypatch.setattr(orders_module, "_status_stream", finite_stream)
    app = make_app(core=FakeCore(status=status_body()), hub=OrderStatusHub())

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}/stream",
            headers={**HEADERS, "Last-Event-ID": raw_last_event_id},
        )

    assert response.status_code == 200
    assert captured["last_event_id"] is None
