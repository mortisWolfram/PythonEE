from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class BffSettings(BaseSettings):
    """Runtime settings shared by all BFFs.

    Environment variables use the ``BFF_`` prefix, e.g.
    ``BFF_CORE_API_URL=http://core:8000``.
    """

    model_config = SettingsConfigDict(
        env_prefix="BFF_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    service_name: str = "bff"
    manifest_path: Path = Field(default=Path("client-manifest.yaml"))
    core_api_url: str = "http://localhost:8000"
    core_api_timeout_s: float = 2.0
    core_api_retries: int = 2
    kafka_bootstrap_servers: str = "localhost:9094"
    kafka_client_id: str | None = None
    log_level: str = "INFO"
