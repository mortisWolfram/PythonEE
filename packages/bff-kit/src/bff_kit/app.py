from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from bff_kit.core_client import CoreClient
from bff_kit.errors import install_error_handlers, install_request_id_middleware
from bff_kit.kafka import CommandProducer, KafkaEventConsumer, MessageHandler
from bff_kit.logging import configure_logging
from bff_kit.manifest import ClientManifest, KafkaBinding, load_manifest
from bff_kit.settings import BffSettings

log = structlog.get_logger(__name__)

Subscriber = tuple[KafkaBinding, KafkaEventConsumer, asyncio.Task[None]]


def _resolve_group(
    group: str | None,
    instance_id: str | None,
    service_name: str,
    event_type: str,
) -> str:
    """Resolve a consumer group, substituting the per-instance placeholder.

    A missing group falls back to ``<service>.<event type>.<instance>`` so each
    BFF instance gets its own group (broadcast semantics for realtime).
    """
    instance = instance_id or f"{socket.gethostname()}-{os.getpid()}"
    if group is None:
        return f"{service_name}.{event_type}.{instance}"
    return group.replace("<instance>", instance).replace("{instance}", instance)


def create_app(
    *,
    settings: BffSettings | None = None,
    manifest: ClientManifest | None = None,
    manifest_path: str | Path | None = None,
    subscribe_handlers: Mapping[str, MessageHandler] | None = None,
    instance_id: str | None = None,
    consumer_factory: Callable[..., KafkaEventConsumer] | None = None,
) -> FastAPI:
    """Build a BFF FastAPI app from a validated client manifest."""
    resolved_settings = settings or BffSettings()
    configure_logging(resolved_settings.log_level)
    if manifest is None:
        path = manifest_path or resolved_settings.manifest_path
        manifest = load_manifest(path)

    handlers: Mapping[str, MessageHandler] = subscribe_handlers or {}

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

        subscribers: list[Subscriber] = []
        for binding in manifest.kafka.subscribes:
            handler = handlers.get(binding.type)
            if handler is None:
                # Declared in the manifest but not wired by this BFF yet: keep
                # running instead of failing startup.
                log.warning(
                    "bff_subscription_not_wired",
                    type=binding.type,
                    topic=binding.topic,
                )
                continue
            group = _resolve_group(
                binding.group,
                instance_id,
                resolved_settings.service_name,
                binding.type,
            )
            factory: Callable[..., KafkaEventConsumer] = (
                consumer_factory or KafkaEventConsumer.from_settings
            )
            consumer = factory(
                resolved_settings,
                topic=binding.topic,
                group_id=group,
                handler=handler,
            )
            task = asyncio.create_task(
                consumer.run(),
                name=f"subscribe:{binding.type}",
            )
            subscribers.append((binding, consumer, task))

        app.state.core = core
        app.state.producer = producer
        app.state.subscribers = subscribers
        try:
            yield
        finally:
            for _, consumer, _ in subscribers:
                await consumer.stop()
            if subscribers:
                await asyncio.gather(
                    *(task for _, _, task in subscribers),
                    return_exceptions=True,
                )
            app.state.subscribers = []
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
    app.state.subscribers = []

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
