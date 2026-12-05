from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID


class CourierCandidate(Protocol):
    """Minimal shape needed to rank couriers (satisfied by ``CourierInfo``)."""

    @property
    def id(self) -> UUID: ...


def select_courier[TCandidate: CourierCandidate](
    candidates: Sequence[TCandidate],
    active_counts: Mapping[UUID, int],
) -> TCandidate | None:
    """Pick the least loaded courier.

    Primary key: number of active deliveries. Tie-break: ``courierId``
    compared as a string so the choice is stable across processes.
    Returns ``None`` when there are no candidates.
    """
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda candidate: (
            active_counts.get(candidate.id, 0),
            str(candidate.id),
        ),
    )
