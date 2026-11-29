from __future__ import annotations

from uuid import UUID

import pytest

from bff_kit.errors import ProblemError
from bff_kit.idempotency import (
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
)


def test_idempotency_key_is_message_id() -> None:
    key = UUID("00000000-0000-4000-8000-000000000001")

    assert message_id_from_idempotency_key(str(key)) == key


def test_invalid_idempotency_key_is_problem() -> None:
    with pytest.raises(ProblemError) as excinfo:
        message_id_from_idempotency_key("not-a-uuid")

    assert excinfo.value.status == 400
    assert "Idempotency-Key" in (excinfo.value.detail or "")


def test_order_id_is_deterministic() -> None:
    key = UUID("00000000-0000-4000-8000-000000000001")

    first = order_id_from_idempotency_key(key)
    second = order_id_from_idempotency_key(key)

    assert first == second
    assert first.version == 5
    assert first != key
