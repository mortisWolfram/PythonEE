from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.identity.domain.entities import User
from modules.identity.domain.value_objects import (
    Capabilities,
    Email,
    Role,
    UserId,
)
from modules.identity.infrastructure.repository import SQLAlchemyUserRepository

pytestmark = pytest.mark.integration


def _user(
    *,
    email: str = "alice@example.com",
    role: Role = Role.CUSTOMER,
    caps: frozenset[str] = frozenset({"orders.order.create"}),
    tenant_id: str | None = "tenant-1",
) -> User:
    return User.register(
        email=Email(email),
        role=role,
        capabilities=Capabilities(caps),
        tenant_id=tenant_id,
    )


async def test_add_then_get(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = _user()

    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        await repo.add(user)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        loaded = await repo.get(user.id)

    assert loaded is not None
    assert loaded.id == user.id
    assert loaded.email == user.email
    assert loaded.role is Role.CUSTOMER
    assert loaded.capabilities.has("orders.order.create") is True
    assert loaded.is_active is True
    assert loaded.tenant_id == "tenant-1"


async def test_find_by_email(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user = _user(email="bob@example.com")

    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        await repo.add(user)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        loaded = await repo.find_by_email(Email("BOB@example.com"))  # case-insensitive

    assert loaded is not None
    assert loaded.id == user.id


async def test_find_by_email_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        assert await repo.find_by_email(Email("nobody@example.com")) is None


async def test_get_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyUserRepository(session)
        assert await repo.get(UserId.generate()) is None
