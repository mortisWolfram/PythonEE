"""Phase 5 acceptance: composition-root wiring without Kafka/Postgres.

``build_container`` only *constructs* objects — aiokafka consumers/producers
connect lazily on ``start()`` — so these tests never call ``Container.start``
and never open a network connection.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest_asyncio

from container import Container, build_container
from modules.delivery.application.query_handlers import (
    GetDeliveryHandler,
    ListDeliveriesHandler,
)
from modules.delivery.infrastructure.assignment_sweeper import (
    DeliveryAssignmentSweeper,
)
from shared.config.settings import Settings
from shared.kafka.consumer import KafkaConsumer

# The four Phase 5 consumers: group suffix -> topic that must be subscribed.
PHASE5_CONSUMERS: dict[str, str] = {
    "delivery.order-placed": "orders.events.order-placed.v1",
    "delivery.order-shipped": "orders.events.order-shipped.v1",
    "delivery.mark-delivered": "delivery.commands.mark-delivered.v1",
    "orders.delivery-completed": "delivery.events.delivery-completed.v1",
}


def _settings() -> Settings:
    """Dummy settings; explicit kwargs override anything read from ``.env``."""
    return Settings(
        database_url="postgresql+asyncpg://test:test@127.0.0.1:5432/test",
        kafka_bootstrap_servers="127.0.0.1:9092",
        kafka_group_id="wiring-test",
    )


def _group_id(consumer: KafkaConsumer) -> str | None:
    """``group_id`` of the wrapped ``AIOKafkaConsumer`` (aiokafka keeps it private)."""
    underlying: Any = consumer._consumer
    group_id: str | None = getattr(underlying, "_group_id", None)
    return group_id


def _subscription_topics(consumer: KafkaConsumer) -> frozenset[str] | None:
    """Subscribed topics of the wrapped ``AIOKafkaConsumer``.

    aiokafka exposes no public pre-start API for the subscription, so we read
    ``_subscription._subscription._topics`` (the same state ``subscribe()``
    fills in the constructor).
    """
    underlying: Any = consumer._consumer
    subscription: Any = getattr(underlying, "_subscription", None)
    state: Any = getattr(subscription, "_subscription", None)
    topics: frozenset[str] | None = getattr(state, "_topics", None)
    return topics


async def _close_quietly(container: Container) -> None:
    """Release the aiokafka/engine objects created by ``build_container``.

    They were never started, but aiokafka still warns about unclosed
    resources on GC unless ``stop()``/``close()`` ran.
    """
    for consumer in container.consumers:
        underlying: Any = consumer._consumer
        await underlying.stop()
    await container._producer.stop()
    await container._engine.dispose()


@pytest_asyncio.fixture
async def container() -> AsyncIterator[Container]:
    built = build_container(_settings())
    try:
        yield built
    finally:
        await _close_quietly(built)


async def test_build_container_smoke_returns_container(container: Container) -> None:
    assert isinstance(container, Container)


async def test_container_exposes_delivery_query_handlers(container: Container) -> None:
    assert isinstance(container.list_deliveries, ListDeliveriesHandler)
    assert isinstance(container.get_delivery, GetDeliveryHandler)
    assert len(container.consumers) == 9


async def test_container_exposes_public_assignment_sweeper_property(
    container: Container,
) -> None:
    """Acceptance criterion T-A.1: ``container.assignment_sweeper`` exists.

    Known defect: ``Container`` only stores ``_assignment_sweeper`` and never
    exposes a public property, so this test fails until the composition root
    adds it (analogous to ``list_deliveries``/``get_delivery``).
    """
    # getattr instead of a direct attribute so the failure message names the
    # missing property instead of raising a bare AttributeError.
    sweeper = getattr(container, "assignment_sweeper", None)
    assert isinstance(
        sweeper, DeliveryAssignmentSweeper
    ), "Container.assignment_sweeper public property is missing"


async def test_container_wires_assignment_sweeper_instance(container: Container) -> None:
    """Fallback check: the sweeper instance is wired into the container."""
    assert isinstance(container._assignment_sweeper, DeliveryAssignmentSweeper)


async def test_phase5_consumers_have_expected_topics_and_groups(
    container: Container,
) -> None:
    settings = _settings()
    expected_groups = {
        f"{settings.kafka_group_id}.{suffix}": topic
        for suffix, topic in PHASE5_CONSUMERS.items()
    }
    found: dict[str, frozenset[str] | None] = {}
    for consumer in container.consumers:
        group_id = _group_id(consumer)
        if group_id is not None and group_id in expected_groups:
            found[group_id] = _subscription_topics(consumer)

    missing = set(expected_groups) - set(found)
    assert not missing, f"Phase 5 consumers not wired: {sorted(missing)}"

    for group_id, topics in found.items():
        assert topics == frozenset(
            {expected_groups[group_id]}
        ), f"group {group_id} subscribed to {topics}"


async def test_container_consumers_are_all_distinct_groups(container: Container) -> None:
    """Nine consumers must not fight over one consumer group."""
    group_ids = [_group_id(consumer) for consumer in container.consumers]

    assert len(group_ids) == 9
    assert all(group_ids), "every consumer must carry a group_id"
    assert len(set(group_ids)) == 9, f"duplicate consumer groups: {group_ids}"
