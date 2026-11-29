"""Canonical Kafka topic names (MVP).

Kept in sync with ``doc/contracts/topics.md``. Runtime code should use these
constants instead of string literals; contract tests compare this catalog with
the documentation and ``infra/kafka/create-topics.sh``.
"""

from __future__ import annotations

COMMAND_TOPICS: frozenset[str] = frozenset(
    {
        "catalog.commands.create-product.v1",
        "orders.commands.create.v1",
        "orders.commands.ship.v1",
        "delivery.commands.mark-delivered.v1",
    }
)

EVENT_TOPICS: frozenset[str] = frozenset(
    {
        "orders.events.order-placed.v1",
        "orders.events.order-shipped.v1",
        "orders.events.order-status-changed.v1",
        "delivery.events.delivery-assigned.v1",
        "delivery.events.delivery-completed.v1",
    }
)

SOURCE_TOPICS: frozenset[str] = COMMAND_TOPICS | EVENT_TOPICS

DLQ_SUFFIX = ".dlq.v1"
DLQ_TOPICS: frozenset[str] = frozenset(f"{topic}{DLQ_SUFFIX}" for topic in SOURCE_TOPICS)

KNOWN_TOPICS: frozenset[str] = SOURCE_TOPICS | DLQ_TOPICS


def dlq_topic(source_topic: str) -> str:
    """Return the DLQ topic for ``source_topic`` (``{topic}.dlq.v1``)."""
    return f"{source_topic}{DLQ_SUFFIX}"
