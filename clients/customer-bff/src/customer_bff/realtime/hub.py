"""In-process fan-out for order status events.

The MVP runs a single BFF instance per deployment, so an in-memory hub is
enough: Kafka delivers every event to the instance, the hub fans it out to
connected SSE subscribers. A future multi-instance deployment would replace
this with Redis pub/sub behind the same interface.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import structlog

from customer_bff.schemas import OrderStatusEvent

log = structlog.get_logger(__name__)

# ``(tenant_id or "", order_id)``; tenant isolation is part of the key so two
# tenants observing the same order id can never receive each other's frames.
HubKey = tuple[str, str]

_DEFAULT_QUEUE_SIZE = 128


class OrderStatusHub:
    """Fan-out of ``OrderStatusEvent`` frames to per-order subscribers."""

    def __init__(self, *, max_queue_size: int = _DEFAULT_QUEUE_SIZE) -> None:
        self._max_queue_size = max_queue_size
        # ``None`` is a close sentinel for a slow subscriber.
        self._subscribers: dict[HubKey, set[asyncio.Queue[OrderStatusEvent | None]]] = {}

    def subscriber_count(self, key: HubKey) -> int:
        """Number of live subscribers for ``key`` (used by tests/metrics)."""
        return len(self._subscribers.get(key, ()))

    @asynccontextmanager
    async def subscribe(
        self, key: HubKey
    ) -> AsyncIterator[asyncio.Queue[OrderStatusEvent | None]]:
        """Register a bounded queue and always unregister it on exit."""
        queue: asyncio.Queue[OrderStatusEvent | None] = asyncio.Queue(
            maxsize=self._max_queue_size
        )
        self._subscribers.setdefault(key, set()).add(queue)
        try:
            yield queue
        finally:
            subscribers = self._subscribers.get(key)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(key, None)

    def publish(self, key: HubKey, frame: OrderStatusEvent) -> None:
        """Deliver ``frame`` to every subscriber without ever blocking.

        A subscriber whose bounded queue is full is considered too slow: it is
        dropped from the hub and receives a close sentinel so its SSE stream
        ends instead of silently missing events.
        """
        for queue in tuple(self._subscribers.get(key, ())):
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                self._close_slow_subscriber(key, queue)

    def _close_slow_subscriber(
        self, key: HubKey, queue: asyncio.Queue[OrderStatusEvent | None]
    ) -> None:
        subscribers = self._subscribers.get(key)
        if subscribers is not None:
            subscribers.discard(queue)
            if not subscribers:
                self._subscribers.pop(key, None)

        # Make room for the sentinel so the stream can observe the close.
        with suppress(asyncio.QueueEmpty):
            queue.get_nowait()
        with suppress(asyncio.QueueFull):
            queue.put_nowait(None)

        log.warning(
            "order_status_subscriber_overflow",
            tenant_id=key[0],
            order_id=key[1],
            max_queue_size=self._max_queue_size,
        )
