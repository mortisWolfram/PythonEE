from __future__ import annotations

from abc import abstractmethod

from modules.identity.domain.entities import User
from modules.identity.domain.value_objects import Email, Role, UserId
from shared.domain.repository import Repository


class UserRepository(Repository[User, UserId]):
    """Port for User persistence. ``add``/``get`` inherited."""

    @abstractmethod
    async def find_by_email(self, email: Email) -> User | None: ...

    @abstractmethod
    async def list_active_by_role(
        self, role: Role, tenant_id: str | None = None
    ) -> list[User]:
        """Active users of ``role``, tenant-scoped, ordered by ``id``."""
        ...
