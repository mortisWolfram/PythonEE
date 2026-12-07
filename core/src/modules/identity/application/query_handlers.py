from __future__ import annotations

from collections.abc import Callable

from modules.identity.application.queries import ListActiveCouriers
from modules.identity.application.unit_of_work import IdentityUnitOfWork
from modules.identity.domain.entities import User
from modules.identity.domain.value_objects import Role
from shared.application.query_handler import QueryHandler


class ListActiveCouriersHandler(QueryHandler[ListActiveCouriers, list[User]]):
    def __init__(self, uow_factory: Callable[[], IdentityUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: ListActiveCouriers) -> list[User]:
        async with self._uow_factory() as uow:
            return await uow.users.list_active_by_role(Role.COURIER, query.tenant_id)
