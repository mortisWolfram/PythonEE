"""Tests for the in-process hub and the Kafka status-event handler."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from _support import ORDER_ID, TENANT_ID

from bff_kit import EventEnvelope
from customer_bff.realtime import EVENT_TYPE, OrderStatusEventHandler, OrderStatusHub
from customer_bff.schemas import OrderStatusEvent

KEY = (TENANT_ID, str(ORDER_ID))


def _frame(*, version: int = 4, status: str = "delivered") -> OrderStatusEvent:
    return OrderStatusEvent(
        orderId=str(ORDER_ID),
        status=status,
        fromStatus="shipped",
        changedAt="2026-01-03T00:00:00Z",
        version=version,
    )


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "orderId": str(ORDER_ID),
        "fromStatus": "shipped",
        "toStatus": "delivered",
        "changedAt": "2026-01-03T00:00:00Z",
        "version": 4,
    }
    payload.update(overrides)
    return payload


def _envelope(
    payload: dict[str, Any] | None = None,
    *,
    type_: str = EVENT_TYPE,
    tenant_id: str | None = TENANT_ID,
) -> EventEnvelope:
    return EventEnvelope.new(
        type=type_,
        producer="orders",
        payload=payload if payload is not None else _payload(),
        tenant_id=tenant_id,
    )


# --- hub ---------------------------------------------------------------------


async def test_hub_fans_out_to_all_subscribers() -> None:
    hub = OrderStatusHub()
    frame = _frame()

    async with hub.subscribe(KEY) as first, hub.subscribe(KEY) as second:
        hub.publish(KEY, frame)

        assert first.get_nowait() == frame
        assert second.get_nowait() == frame


async def test_hub_isolates_by_tenant_and_order() -> None:
    hub = OrderStatusHub()

    async with hub.subscribe(KEY) as queue:
        hub.publish(("other-tenant", str(ORDER_ID)), _frame())
        hub.publish((TENANT_ID, "another-order"), _frame())

        assert queue.empty()


async def test_hub_unsubscribes_and_cleans_up() -> None:
    hub = OrderStatusHub()

    async with hub.subscribe(KEY):
        assert hub.subscriber_count(KEY) == 1

    assert hub.subscriber_count(KEY) == 0
    # Publishing to an empty key is a no-op.
    hub.publish(KEY, _frame())


async def test_hub_drops_slow_subscriber_and_signals_close() -> None:
    hub = OrderStatusHub(max_queue_size=1)

    async with hub.subscribe(KEY) as queue:
        hub.publish(KEY, _frame(version=4))
        hub.publish(KEY, _frame(version=5))  # QueueFull -> drop + sentinel

        assert hub.subscriber_count(KEY) == 0
        # The oldest frame was discarded to make room for the close sentinel.
        assert queue.get_nowait() is None


async def test_hub_queue_full_does_not_raise() -> None:
    hub = OrderStatusHub(max_queue_size=1)

    async with hub.subscribe(KEY):
        for version in range(4, 10):
            hub.publish(KEY, _frame(version=version))


# --- consumer ----------------------------------------------------------------


async def test_handler_publishes_frame_to_hub() -> None:
    hub = OrderStatusHub()
    handler = OrderStatusEventHandler(hub)

    async with hub.subscribe(KEY) as queue:
        await handler(_envelope())

        frame = queue.get_nowait()

    assert frame.order_id == ORDER_ID
    assert frame.status == "delivered"
    assert frame.from_status == "shipped"
    assert frame.version == 4


async def test_handler_uses_tenant_from_envelope() -> None:
    hub = OrderStatusHub()
    handler = OrderStatusEventHandler(hub)
    tenant_key = ("tenant-2", str(ORDER_ID))

    async with hub.subscribe(tenant_key) as queue:
        await handler(_envelope(tenant_id="tenant-2"))
        assert queue.get_nowait().version == 4

    assert hub.subscriber_count(KEY) == 0


async def test_handler_accepts_optional_changed_by_and_reason() -> None:
    hub = OrderStatusHub()
    handler = OrderStatusEventHandler(hub)
    payload = _payload(
        changedBy={"role": "courier", "id": "8f8f8f8f-8f8f-4f8f-8f8f-8f8f8f8f8f8f"},
        reason="delivery_completed",
    )

    async with hub.subscribe(KEY) as queue:
        await handler(_envelope(payload))
        assert queue.get_nowait().status == "delivered"


@pytest.mark.parametrize(
    "payload",
    [
        _payload(toStatus="unknown"),
        _payload(changedAt="not-a-date"),
        {key: value for key, value in _payload().items() if key != "toStatus"},
        _payload(extraField=True),
    ],
)
async def test_handler_ignores_malformed_payload(payload: dict[str, Any]) -> None:
    hub = OrderStatusHub()
    handler = OrderStatusEventHandler(hub)

    async with hub.subscribe(KEY) as queue:
        await handler(_envelope(payload))
        assert queue.empty()


async def test_handler_ignores_unexpected_event_type() -> None:
    hub = OrderStatusHub()
    handler = OrderStatusEventHandler(hub)

    async with hub.subscribe(KEY) as queue:
        await handler(_envelope(type_="orders.events.something-else"))
        assert queue.empty()


async def test_handler_does_not_block_on_a_full_hub() -> None:
    hub = OrderStatusHub(max_queue_size=1)
    handler = OrderStatusEventHandler(hub)

    async with hub.subscribe(KEY) as queue:
        await handler(_envelope())
        # Second publish overflows the queue, but the handler must return.
        await asyncio.wait_for(handler(_envelope(_payload(version=5))), 1)

        assert hub.subscriber_count(KEY) == 0
        assert queue.get_nowait() is None
