from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import Header

from shared.http.errors import ProblemError

Role = Literal["customer", "seller", "courier"]

_ROLES: frozenset[str] = frozenset({"customer", "seller", "courier"})


@dataclass(frozen=True)
class Identity:
    """Trusted identity forwarded by a BFF (dev/MVP auth-stub)."""

    user_id: UUID
    role: Role
    tenant_id: str | None = None


async def get_identity(
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
    x_user_role: Annotated[str | None, Header(alias="X-User-Role")] = None,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> Identity:
    """Parse identity headers; the core trusts them because only BFFs call it."""
    if not x_user_id or not x_user_role:
        raise ProblemError(
            401,
            "Unauthorized",
            detail="X-User-Id and X-User-Role headers are required",
        )

    try:
        user_id = UUID(x_user_id)
    except ValueError as exc:
        raise ProblemError(401, "Unauthorized", detail="X-User-Id must be a UUID") from exc

    if x_user_role not in _ROLES:
        raise ProblemError(401, "Unauthorized", detail="unknown X-User-Role")

    return Identity(
        user_id=user_id,
        role=cast(Role, x_user_role),
        tenant_id=x_tenant_id,
    )
