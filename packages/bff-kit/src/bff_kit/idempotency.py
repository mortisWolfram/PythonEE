"""Idempotency helpers shared by BFF write endpoints.

The public API requires ``Idempotency-Key`` to be a UUID. The same key becomes
the command ``messageId`` so a retry is de-duplicated by the core consumers.
For checkout the order id is derived deterministically with UUIDv5, which lets
the BFF answer ``202`` before the command is processed.
"""

from __future__ import annotations

from uuid import NAMESPACE_URL, UUID, uuid5

from bff_kit.errors import ProblemError

ORDER_NAMESPACE = uuid5(NAMESPACE_URL, "https://python-ee.local/orders")


def message_id_from_idempotency_key(raw: str) -> UUID:
    """Parse ``Idempotency-Key`` or raise an RFC 7807 ``400``."""
    try:
        return UUID(raw)
    except (TypeError, ValueError) as exc:
        raise ProblemError(
            400,
            "Bad Request",
            detail="Idempotency-Key must be a UUID",
        ) from exc


def order_id_from_idempotency_key(key: UUID) -> UUID:
    """Deterministic order id for a checkout idempotency key."""
    return uuid5(ORDER_NAMESPACE, str(key))
