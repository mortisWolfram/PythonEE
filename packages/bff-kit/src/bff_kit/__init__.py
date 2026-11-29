"""Shared runtime for PythonEE BFF services."""

from bff_kit.app import create_app
from bff_kit.auth import Identity, get_identity, require_capability
from bff_kit.core_client import CoreClient
from bff_kit.errors import Problem, ProblemError
from bff_kit.idempotency import (
    ORDER_NAMESPACE,
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
)
from bff_kit.kafka import CommandProducer, EventEnvelope, KafkaEventConsumer
from bff_kit.logging import configure_logging
from bff_kit.manifest import (
    ClientManifest,
    KafkaBinding,
    KafkaConfig,
    ManifestError,
    ReadModel,
    UiConfig,
    load_manifest,
)
from bff_kit.settings import BffSettings
from bff_kit.sse import ServerSentEvent, event_stream
from bff_kit.topics import (
    COMMAND_TOPICS,
    DLQ_SUFFIX,
    DLQ_TOPICS,
    EVENT_TOPICS,
    KNOWN_TOPICS,
    SOURCE_TOPICS,
    dlq_topic,
)

__all__ = [
    "COMMAND_TOPICS",
    "DLQ_SUFFIX",
    "DLQ_TOPICS",
    "EVENT_TOPICS",
    "KNOWN_TOPICS",
    "ORDER_NAMESPACE",
    "SOURCE_TOPICS",
    "BffSettings",
    "ClientManifest",
    "CommandProducer",
    "CoreClient",
    "EventEnvelope",
    "Identity",
    "KafkaBinding",
    "KafkaConfig",
    "KafkaEventConsumer",
    "ManifestError",
    "Problem",
    "ProblemError",
    "ReadModel",
    "ServerSentEvent",
    "UiConfig",
    "configure_logging",
    "create_app",
    "dlq_topic",
    "event_stream",
    "get_identity",
    "load_manifest",
    "message_id_from_idempotency_key",
    "order_id_from_idempotency_key",
    "require_capability",
]
