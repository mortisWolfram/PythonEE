from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class CourierInfo:
    """Read-only view of an active identity user with the courier role."""

    id: UUID
    tenant_id: str | None = None


class CourierDirectory(ABC):
    """Port over the identity module's active-courier query (ADR-0008 §3)."""

    @abstractmethod
    async def list_active(self, tenant_id: str | None) -> list[CourierInfo]: ...

    @abstractmethod
    async def get_active(
        self, courier_id: UUID, tenant_id: str | None
    ) -> CourierInfo | None:
        """Return the courier only if it is active (and visible in the tenant)."""
        ...
