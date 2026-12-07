"""Lifecycle tests for Kafka subscriptions in ``create_app``.

No real Kafka is involved: a fake consumer factory records creation, ``run()``
and ``stop()`` calls. The lifespan is driven directly through the router so the
tests stay dependency-free (no ``asgi-lifespan``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from bff_kit.app import _resolve_group, create_app
from bff_kit.kafka import EventEnvelope
from bff_kit.manifest import ClientManifest, KafkaBinding, KafkaConfig
from bff_kit.settings import BffSettings


class FakeConsumer:
    """Minimal ``KafkaEventConsumer`` stand-in with observable lifecycle."""

    def __init__(self, *, topic: str, group_id: str, handler: Callable[..., Any]) -> None:
        self.topic = topic
        self.group_id = group_id
        self.handler = handler
        self.run_calls = 0
        self.stop_calls = 0
        self._stopped = asyncio.Event()

    async def run(self) -> None:
        self.run_calls += 1
        await self._stopped.wait()

    async def stop(self) -> None:
        self.stop_calls += 1
        self._stopped.set()


class _RecordingLog:
    """Captures ``log.warning`` calls instead of emitting JSON logs."""

    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kwargs: Any) -> None:
        self.warnings.append((event, kwargs))

    def info(self, event: str, **kwargs: Any) -> None:
        pass


def _factory(created: list[FakeConsumer]) -> Callable[..., FakeConsumer]:
    def factory(
        settings: BffSettings,
        *,
        topic: str,
        group_id: str,
        handler: Callable[..., Any],
    ) -> FakeConsumer:
        consumer = FakeConsumer(topic=topic, group_id=group_id, handler=handler)
        created.append(consumer)
        return consumer

    return factory


async def _handler(envelope: EventEnvelope) -> None:
    pass


def _binding(*, group: str | None = None) -> KafkaBinding:
    return KafkaBinding(
        topic="delivery.events.delivery-assigned.v1",
        type="delivery.events.delivery-assigned",
        group=group,
    )


def _manifest(
    *,
    produces: list[KafkaBinding] | None = None,
    subscribes: list[KafkaBinding] | None = None,
) -> ClientManifest:
    return ClientManifest(
        name="courier",
        version="0.1.0",
        role="courier",
        capabilities=["delivery.delivery.read.own"],
        kafka=KafkaConfig(
            produces=produces or [],
            subscribes=subscribes or [],
            replies=[],
        ),
    )


# --- create_app lifecycle ----------------------------------------------------


async def test_no_subscriptions_creates_no_consumers() -> None:
    created: list[FakeConsumer] = []
    app = create_app(
        manifest=_manifest(),
        subscribe_handlers={},
        consumer_factory=_factory(created),
    )

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert app.state.subscribers == []
        # No ``produces`` in the manifest -> no Kafka producer either.
        assert app.state.producer is None

    assert created == []


async def test_subscription_with_handler_runs_until_shutdown() -> None:
    created: list[FakeConsumer] = []
    binding = _binding()
    app = create_app(
        manifest=_manifest(subscribes=[binding]),
        subscribe_handlers={binding.type: _handler},
        consumer_factory=_factory(created),
        instance_id="instance-1",
    )

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert len(created) == 1
        consumer = created[0]
        assert consumer.run_calls == 1
        assert consumer.stop_calls == 0
        assert consumer.topic == binding.topic
        assert consumer.group_id == "bff.delivery.events.delivery-assigned.instance-1"

        (stored_binding, stored_consumer, task) = app.state.subscribers[0]
        assert stored_binding is binding
        assert stored_consumer is consumer
        assert not task.done()

    assert consumer.stop_calls == 1
    assert task.done()
    assert app.state.subscribers == []


async def test_subscription_without_handler_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _RecordingLog()
    monkeypatch.setattr("bff_kit.app.log", recorder)
    created: list[FakeConsumer] = []
    binding = _binding(group="courier-bff.realtime.local")
    app = create_app(
        manifest=_manifest(subscribes=[binding]),
        consumer_factory=_factory(created),
    )

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert app.state.subscribers == []
        assert app.state.producer is None

    assert created == []
    assert recorder.warnings == [
        (
            "bff_subscription_not_wired",
            {"type": binding.type, "topic": binding.topic},
        )
    ]


async def test_subscription_group_placeholder_is_substituted() -> None:
    created: list[FakeConsumer] = []
    binding = _binding(group="courier-bff.realtime.<instance>")
    app = create_app(
        manifest=_manifest(subscribes=[binding]),
        subscribe_handlers={binding.type: _handler},
        consumer_factory=_factory(created),
        instance_id="pod-7",
    )

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        (consumer,) = created
        assert consumer.group_id == "courier-bff.realtime.pod-7"


# --- _resolve_group ----------------------------------------------------------


def test_resolve_group_substitutes_both_placeholders() -> None:
    assert (
        _resolve_group(
            "courier-bff.realtime.<instance>",
            "host-1",
            "courier-bff",
            "delivery.events.delivery-assigned",
        )
        == "courier-bff.realtime.host-1"
    )
    assert _resolve_group("group.{instance}", "host-1", "svc", "type") == "group.host-1"


def test_resolve_group_defaults_to_per_instance_group() -> None:
    assert (
        _resolve_group(None, "host-1", "courier-bff", "delivery.events.delivery-assigned")
        == "courier-bff.delivery.events.delivery-assigned.host-1"
    )


def test_resolve_group_keeps_static_group() -> None:
    assert _resolve_group("static.group", "host-1", "svc", "type") == "static.group"
