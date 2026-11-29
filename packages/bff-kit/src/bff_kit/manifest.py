from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from bff_kit.topics import KNOWN_TOPICS

Role = Literal["customer", "seller", "courier"]

_TOPIC_PATTERN = r"^[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)+$"
_CAPABILITY_PATTERN = r"^[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)+$"


class ManifestError(RuntimeError):
    """Raised when a client manifest is missing or invalid."""


class KafkaBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str = Field(pattern=_TOPIC_PATTERN)
    type: str = Field(pattern=_TOPIC_PATTERN)
    group: str | None = None


class KafkaConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    produces: list[KafkaBinding]
    subscribes: list[KafkaBinding]
    replies: list[str]


class ReadModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    method: Literal["GET"] = "GET"
    path: str = Field(pattern=r"^/")
    source: str = Field(pattern=r"^GET /")


class UiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    theme: str | None = None
    modules: list[str] = Field(default_factory=list)
    routes: list[str] = Field(default_factory=list)


class ClientManifest(BaseModel):
    """Declarative contract for one BFF client."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    role: Role
    capabilities: list[str] = Field(min_length=1)
    kafka: KafkaConfig
    read_models: list[ReadModel] = Field(default_factory=list)
    ui: UiConfig | None = None
    features: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_contract(self) -> ClientManifest:
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("capabilities must be unique")
        for capability in self.capabilities:
            if not re.fullmatch(_CAPABILITY_PATTERN, capability):
                raise ValueError(f"invalid capability: {capability!r}")
        if self.kafka.replies:
            raise ValueError(
                "kafka.replies is reserved for future request-reply; "
                "MVP requires an empty list"
            )

        bindings = [*self.kafka.produces, *self.kafka.subscribes]
        seen: set[tuple[str, str]] = set()
        for binding in bindings:
            if binding.topic not in KNOWN_TOPICS:
                raise ValueError(f"unknown Kafka topic: {binding.topic}")
            key = (binding.topic, binding.type)
            if key in seen:
                raise ValueError(f"duplicate Kafka binding: {binding.topic} / {binding.type}")
            seen.add(key)

        read_model_ids = [rm.id for rm in self.read_models]
        if len(set(read_model_ids)) != len(read_model_ids):
            raise ValueError("read_models ids must be unique")
        return self


def load_manifest(path: str | Path) -> ClientManifest:
    """Load and validate ``client-manifest.yaml``."""
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise ManifestError(f"client manifest not found: {manifest_path}")

    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ManifestError(f"cannot read client manifest {manifest_path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ManifestError(f"invalid YAML in {manifest_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ManifestError(f"client manifest must be a YAML mapping: {manifest_path}")

    try:
        return ClientManifest.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError
        raise ManifestError(f"invalid client manifest {manifest_path}: {exc}") from exc
