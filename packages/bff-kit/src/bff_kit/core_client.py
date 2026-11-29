from __future__ import annotations

import asyncio
from typing import Any

import httpx

from bff_kit.auth import Identity
from bff_kit.errors import ProblemError


def _problem_from_response(response: httpx.Response) -> ProblemError:
    title = "Core API error"
    detail: str | None = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        title = str(body.get("title") or body.get("detail") or title)
        detail = body.get("detail") if isinstance(body.get("detail"), str) else None
    return ProblemError(response.status_code, title, detail=detail)


class CoreClient:
    """HTTP client for the internal core read API.

    Only ``GET`` is exposed by design: all writes go through Kafka.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 2.0,
        retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._retries = max(retries, 0)
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout_s),
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def get(
        self,
        path: str,
        *,
        identity: Identity | None = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        response = await self._request(
            "GET",
            path,
            identity=identity,
            params=params,
            request_id=request_id,
        )
        if response.status_code >= 400:
            raise _problem_from_response(response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ProblemError(502, "Bad Gateway", detail="core returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise ProblemError(502, "Bad Gateway", detail="core returned non-object JSON")
        return data

    async def health(self) -> bool:
        """Check the core read API readiness (process + database)."""
        try:
            response = await self._client.get("/ready")
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def _request(
        self,
        method: str,
        path: str,
        *,
        identity: Identity | None = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> httpx.Response:
        headers: dict[str, str] = {}
        if identity is not None:
            headers["X-User-Id"] = str(identity.user_id)
            headers["X-User-Role"] = identity.role
            if identity.tenant_id:
                headers["X-Tenant-Id"] = identity.tenant_id
        if request_id:
            headers["X-Request-Id"] = request_id

        last_timeout: httpx.TimeoutException | None = None
        last_error: httpx.HTTPError | None = None

        for attempt in range(self._retries + 1):
            try:
                response = await self._client.request(
                    method,
                    path,
                    params=params,
                    headers=headers,
                )
            except httpx.TimeoutException as exc:
                last_timeout = exc
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if response.status_code < 500 or attempt >= self._retries:
                    return response
                await asyncio.sleep(0.1 * (2**attempt))
                continue

            if attempt >= self._retries:
                break
            await asyncio.sleep(0.1 * (2**attempt))

        if last_timeout is not None:
            raise ProblemError(
                504,
                "Gateway Timeout",
                detail="core read API did not respond in time",
            )
        raise ProblemError(
            502,
            "Bad Gateway",
            detail=f"core read API is unavailable: {last_error}",
        )
