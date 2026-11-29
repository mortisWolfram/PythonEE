from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from bff_kit.core_client import CoreClient
from bff_kit.errors import install_error_handlers, install_request_id_middleware
from bff_kit.kafka import CommandProducer
from bff_kit.logging import configure_logging
from bff_kit.manifest import ClientManifest, load_manifest
from bff_kit.settings import BffSettings

log = structlog.get_logger(__name__)


def create_app(
    *,
    settings: BffSettings | None = None,
    manifest: ClientManifest | None = None,
    manifest_path: str | Path | None = None,
) -> FastAPI:
    """Build a BFF FastAPI app from a validated client manifest."""
    resolved_settings = settings or BffSettings()
    configure_logging(resolved_settings.log_level)
    if manifest is None:
        path = manifest_path or resolved_settings.manifest_path
        manifest = load_manifest(path)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        core = CoreClient(
            resolved_settings.core_api_url,
            timeout_s=resolved_settings.core_api_timeout_s,
            retries=resolved_settings.core_api_retries,
        )
        producer: CommandProducer | None = None
        if manifest.kafka.produces:
            producer = CommandProducer.from_settings(resolved_settings)
            await producer.start()

        app.state.core = core
        app.state.producer = producer
        try:
            yield
        finally:
            if producer is not None:
                await producer.stop()
            await core.close()
            app.state.core = None
            app.state.producer = None

    app = FastAPI(
        title=f"PythonEE {manifest.name.capitalize()} BFF",
        version=manifest.version,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.manifest = manifest

    install_request_id_middleware(app)
    install_error_handlers(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready() -> JSONResponse:
        core: CoreClient | None = getattr(app.state, "core", None)
        if core is None:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "reason": "app not started"},
            )
        if not await core.health():
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "reason": "core read API"},
            )
        return JSONResponse(status_code=200, content={"status": "ready"})

    log.info(
        "bff_app_created",
        service=resolved_settings.service_name,
        client=manifest.name,
        role=manifest.role,
    )
    return app
