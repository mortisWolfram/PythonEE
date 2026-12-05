from __future__ import annotations

from dataclasses import dataclass

from shared.application.query import Query


@dataclass(frozen=True)
class ListActiveCouriers(Query):
    """Read-side request: active users with the ``courier`` role."""

    tenant_id: str | None = None
