from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request

from bff_kit.errors import ProblemError
from bff_kit.manifest import ClientManifest, Role


class Identity:
    """Trusted dev identity extracted from gateway headers (MVP auth-stub)."""

    __slots__ = ("role", "tenant_id", "user_id")

    def __init__(self, *, user_id: UUID, role: Role, tenant_id: str | None = None) -> None:
        self.user_id = user_id
        self.role = role
        self.tenant_id = tenant_id

    def __repr__(self) -> str:
        return f"Identity(user_id={self.user_id!r}, role={self.role!r})"


async def get_identity(
    request: Request,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
    x_user_role: Annotated[str | None, Header(alias="X-User-Role")] = None,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> Identity:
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

    if x_user_role not in {"customer", "seller", "courier"}:
        raise ProblemError(401, "Unauthorized", detail="unknown X-User-Role")

    manifest: ClientManifest = request.app.state.manifest
    if x_user_role != manifest.role:
        raise ProblemError(
            403,
            "Forbidden",
            detail=f"role {x_user_role!r} is not allowed for {manifest.name} BFF",
        )

    tenant_id = (x_tenant_id or "").strip() or None
    return Identity(user_id=user_id, role=x_user_role, tenant_id=tenant_id)


def require_capability(
    capability: str,
) -> Callable[[Request, Identity], Awaitable[Identity]]:
    """Dependency factory: require an identity that has ``capability``."""

    async def dependency(
        request: Request,
        identity: Annotated[Identity, Depends(get_identity)],
    ) -> Identity:
        manifest: ClientManifest = request.app.state.manifest
        if capability not in manifest.capabilities:
            raise ProblemError(
                403,
                "Forbidden",
                detail=f"capability {capability!r} is not declared in the manifest",
            )
        return identity

    return dependency
