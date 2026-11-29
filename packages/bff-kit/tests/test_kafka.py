from __future__ import annotations

from uuid import uuid4

from bff_kit.kafka import EventEnvelope


def test_envelope_roundtrip() -> None:
    envelope = EventEnvelope.new(
        type="orders.commands.create",
        producer="customer-bff",
        payload={"orderId": str(uuid4())},
        tenant_id="tenant-1",
    )

    restored = EventEnvelope.from_bytes(envelope.to_bytes())

    assert restored == envelope
    assert b"messageId" in envelope.to_bytes()
    assert b"message_id" not in envelope.to_bytes()
    assert b"tenantId" in envelope.to_bytes()
    assert b"causationId" not in envelope.to_bytes()


def test_envelope_uses_supplied_message_id() -> None:
    message_id = uuid4()

    envelope = EventEnvelope.new(
        type="orders.commands.create",
        producer="customer-bff",
        payload={},
        message_id=message_id,
    )

    assert envelope.message_id == message_id
