from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from uuid import uuid4

import httpx
import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

log = structlog.get_logger(__name__)


class Problem(BaseModel):
    """RFC 7807 problem details."""

    type: str
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    traceId: str | None = None


class ProblemError(Exception):
    def __init__(
        self,
        status: int,
        title: str,
        *,
        detail: str | None = None,
        type_: str | None = None,
    ) -> None:
        super().__init__(detail or title)
        self.status = status
        self.title = title
        self.detail = detail
        self.type = type_ or f"https://python-ee.local/problems/{status}"


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or str(uuid4())


def problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str | None = None,
    type_: str | None = None,
) -> JSONResponse:
    problem = Problem(
        type=type_ or f"https://python-ee.local/problems/{status}",
        title=title,
        status=status,
        detail=detail,
        instance=str(request.url.path),
        traceId=_request_id(request),
    )
    return JSONResponse(
        status_code=status,
        content=problem.model_dump(exclude_none=True),
        media_type="application/problem+json",
    )


def install_request_id_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def add_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-Id") or str(uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    async def _problem_error(request: Request, exc: ProblemError) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status,
            title=exc.title,
            detail=exc.detail,
            type_=exc.type,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        response = problem_response(
            request,
            status=422,
            title="Unprocessable Entity",
            detail="request validation failed",
        )
        # Keep the RFC 7807 body and append machine-readable errors.
        data = json.loads(bytes(response.body))
        data["errors"] = exc.errors()
        return JSONResponse(
            status_code=422,
            content=data,
            media_type="application/problem+json",
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status_code,
            title=exc.detail if isinstance(exc.detail, str) else "HTTP error",
            detail=None if isinstance(exc.detail, str) else str(exc.detail),
        )

    @app.exception_handler(httpx.TimeoutException)
    async def _upstream_timeout(
        request: Request, exc: httpx.TimeoutException
    ) -> JSONResponse:
        log.warning("core_api_timeout", path=request.url.path, error=str(exc))
        return problem_response(
            request,
            status=504,
            title="Gateway Timeout",
            detail="core read API did not respond in time",
        )

    @app.exception_handler(httpx.HTTPError)
    async def _upstream_error(request: Request, exc: httpx.HTTPError) -> JSONResponse:
        log.warning("core_api_error", path=request.url.path, error=str(exc))
        return problem_response(
            request,
            status=502,
            title="Bad Gateway",
            detail="core read API is unavailable",
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled_bff_error", path=request.url.path)
        return problem_response(
            request,
            status=500,
            title="Internal Server Error",
            detail="unexpected error",
        )
