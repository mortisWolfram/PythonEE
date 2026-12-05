from __future__ import annotations

from uuid import UUID

from modules.delivery.application.ports import CourierDirectory, CourierInfo
from modules.identity.application.queries import ListActiveCouriers
from modules.identity.application.query_handlers import ListActiveCouriersHandler
from modules.identity.domain.entities import User


class IdentityCourierDirectory(CourierDirectory):
    """``CourierDirectory`` adapter over the identity read-side query (ADR-0008)."""

    def __init__(self, list_active_couriers: ListActiveCouriersHandler) -> None:
        self._list_active_couriers = list_active_couriers

    async def list_active(self, tenant_id: str | None) -> list[CourierInfo]:
        users = await self._list_active_couriers.handle(
            ListActiveCouriers(tenant_id=tenant_id)
        )
        return [_to_info(user) for user in users]

    async def get_active(
        self, courier_id: UUID, tenant_id: str | None
    ) -> CourierInfo | None:
        # The identity port exposes only the active-courier list; the set is
        # small enough for this module to filter it in memory.
        for user in await self._list_active_couriers.handle(
            ListActiveCouriers(tenant_id=tenant_id)
        ):
            if user.id.value == courier_id:
                return _to_info(user)
        return None


def _to_info(user: User) -> CourierInfo:
    return CourierInfo(id=user.id.value, tenant_id=user.tenant_id)
