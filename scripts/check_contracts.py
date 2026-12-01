"""Validate Phase 0/1 contracts and their synchronization with infrastructure.

Checks:
1. Every JSON contract is valid JSON and a valid JSON Schema.
2. Relative ``$ref`` targets in JSON contracts exist.
3. Local ``$ref`` pointers in ``bff-openapi.yaml`` resolve.
4. Every ``clients/*/client-manifest.yaml`` validates against
   ``doc/contracts/manifest.schema.json``.
5. Manifest Kafka topics exist in the topic catalog.
6. The topic table in ``doc/contracts/topics.md`` matches
   ``infra/kafka/create-topics.sh`` (topics, partitions, DLQs).
7. ``bff_kit.topics`` matches the documented topic catalog.

Run from the repository root: ``uv run python scripts/check_contracts.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from bff_kit.topics import DLQ_TOPICS, SOURCE_TOPICS

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "doc" / "contracts"
MANIFEST_SCHEMA = CONTRACTS / "manifest.schema.json"
TOPICS_DOC = CONTRACTS / "topics.md"
TOPICS_SCRIPT = ROOT / "infra" / "kafka" / "create-topics.sh"

_TABLE_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|")
_SCRIPT_ENTRY = re.compile(r'^\s*"([^"]+):(\d+):(\d+)"')
_LOCAL_REF = re.compile(r"^#/")


class ContractError(RuntimeError):
    pass


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"{path.relative_to(ROOT)}: {exc}") from exc


def _load_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ContractError(f"{path.relative_to(ROOT)}: {exc}") from exc


def _walk_refs(node: Any):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _walk_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_refs(item)


def _resolve_pointer(document: Any, pointer: str) -> Any:
    current = document
    for raw_part in pointer.lstrip("/").split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        current = current[int(part)] if isinstance(current, list) else current[part]
    return current


def check_json_contracts() -> None:
    for path in sorted(CONTRACTS.rglob("*.json")):
        document = _load_json(path)
        try:
            jsonschema.Draft202012Validator.check_schema(document)
        except jsonschema.SchemaError as exc:
            raise ContractError(
                f"{path.relative_to(ROOT)}: invalid JSON Schema: {exc.message}"
            ) from exc

        for ref in _walk_refs(document):
            if ref.startswith("#"):
                continue
            target, _, _fragment = ref.partition("#")
            if not (path.parent / target).is_file():
                raise ContractError(
                    f"{path.relative_to(ROOT)}: unresolved relative $ref {ref!r}"
                )


def check_openapi_refs() -> None:
    path = CONTRACTS / "bff-openapi.yaml"
    document = _load_yaml(path)
    if not isinstance(document, dict) or "openapi" not in document:
        raise ContractError(f"{path.relative_to(ROOT)}: missing openapi version")

    for ref in _walk_refs(document):
        if not _LOCAL_REF.match(ref):
            raise ContractError(
                f"{path.relative_to(ROOT)}: only local OpenAPI $refs are supported, got {ref!r}"
            )
        try:
            _resolve_pointer(document, ref[1:])
        except (KeyError, IndexError, ValueError) as exc:
            raise ContractError(f"{path.relative_to(ROOT)}: unresolved $ref {ref!r}") from exc

    def resolve_parameter(parameter: Any) -> Any:
        if isinstance(parameter, dict) and isinstance(parameter.get("$ref"), str):
            return _resolve_pointer(document, parameter["$ref"][1:])
        return parameter

    for route, operations in document.get("paths", {}).items():
        declared = {
            parameter.get("name")
            for parameter in (
                resolve_parameter(item) for item in operations.get("parameters", [])
            )
            if isinstance(parameter, dict) and parameter.get("in") == "path"
        }
        for method, operation in operations.items():
            if method.startswith("x-") or not isinstance(operation, dict):
                continue
            for parameter in operation.get("parameters", []):
                resolved = resolve_parameter(parameter)
                if isinstance(resolved, dict) and resolved.get("in") == "path":
                    declared.add(resolved.get("name"))
        for name in re.findall(r"{([^}]+)}", route):
            if name not in declared:
                raise ContractError(
                    f"{path.relative_to(ROOT)}: path {route} does not declare {{{name}}}"
                )


def check_manifests() -> None:
    schema = _load_json(MANIFEST_SCHEMA)
    validator = jsonschema.Draft202012Validator(schema)

    for path in sorted((ROOT / "clients").glob("*/client-manifest.yaml")):
        manifest = _load_yaml(path)
        errors = sorted(validator.iter_errors(manifest), key=lambda error: list(error.path))
        if errors:
            details = "; ".join(
                f"{'/'.join(str(part) for part in error.path) or '<root>'}: {error.message}"
                for error in errors
            )
            raise ContractError(f"{path.relative_to(ROOT)}: {details}")


def check_manifest_topics() -> None:
    catalog = set(parse_topics_doc())
    for path in sorted((ROOT / "clients").glob("*/client-manifest.yaml")):
        manifest = _load_yaml(path)
        kafka = manifest.get("kafka", {})
        for section in ("produces", "subscribes"):
            for binding in kafka.get(section, []):
                topic = binding.get("topic")
                if topic not in catalog:
                    raise ContractError(
                        f"{path.relative_to(ROOT)}: topic {topic!r} is not in topics.md"
                    )


def parse_topics_doc() -> dict[str, int]:
    topics: dict[str, int] = {}
    for line in TOPICS_DOC.read_text(encoding="utf-8").splitlines():
        match = _TABLE_ROW.match(line)
        if not match:
            continue
        topic, partitions = match.groups()
        if topic in {"Топик", "topic"}:
            continue
        topics[topic] = int(partitions)
    if not topics:
        raise ContractError("topics.md: no topic rows found")
    return topics


def parse_topics_script() -> dict[str, int]:
    topics: dict[str, int] = {}
    for line in TOPICS_SCRIPT.read_text(encoding="utf-8").splitlines():
        match = _SCRIPT_ENTRY.match(line)
        if not match:
            continue
        topic, partitions, _retention = match.groups()
        topics[topic] = int(partitions)
    if not topics:
        raise ContractError("create-topics.sh: no topic entries found")
    return topics


def check_topic_sync() -> None:
    documented = parse_topics_doc()
    scripted = parse_topics_script()

    documented_sources = {topic for topic in documented if not topic.endswith(".dlq.v1")}
    expected = dict(documented)
    for topic in documented_sources:
        expected[f"{topic}.dlq.v1"] = 1

    missing = sorted(set(expected) - set(scripted))
    extra = sorted(set(scripted) - set(expected))
    if missing or extra:
        raise ContractError(
            "topics.md and create-topics.sh differ: "
            f"missing in script={missing}, extra in script={extra}"
        )

    mismatched = sorted(
        topic for topic, partitions in expected.items() if scripted[topic] != partitions
    )
    if mismatched:
        raise ContractError(f"partition mismatch for topics: {mismatched}")


def check_python_topic_catalog() -> None:
    documented = set(parse_topics_doc())
    documented_sources = {topic for topic in documented if not topic.endswith(".dlq.v1")}
    expected_dlqs = {f"{topic}.dlq.v1" for topic in documented_sources}

    if documented_sources != set(SOURCE_TOPICS):
        raise ContractError(
            "bff_kit.topics.SOURCE_TOPICS differs from topics.md: "
            f"missing={sorted(documented_sources - set(SOURCE_TOPICS))}, "
            f"extra={sorted(set(SOURCE_TOPICS) - documented_sources)}"
        )
    if expected_dlqs != set(DLQ_TOPICS):
        raise ContractError(
            "bff_kit.topics.DLQ_TOPICS differs from topics.md: "
            f"missing={sorted(expected_dlqs - set(DLQ_TOPICS))}, "
            f"extra={sorted(set(DLQ_TOPICS) - expected_dlqs)}"
        )


def main() -> int:
    checks = [
        check_json_contracts,
        check_openapi_refs,
        check_manifests,
        check_manifest_topics,
        check_topic_sync,
        check_python_topic_catalog,
    ]
    failures = 0
    for check in checks:
        try:
            check()
        except ContractError as exc:
            failures += 1
            print(f"FAIL {check.__name__}: {exc}", file=sys.stderr)
        else:
            print(f"OK   {check.__name__}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
