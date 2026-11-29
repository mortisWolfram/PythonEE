from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from bff_kit.manifest import ClientManifest, ManifestError, load_manifest


def _manifest(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "customer",
        "version": "0.1.0",
        "role": "customer",
        "capabilities": ["catalog.product.read", "orders.order.create"],
        "kafka": {
            "produces": [
                {"topic": "orders.commands.create.v1", "type": "orders.commands.create"}
            ],
            "subscribes": [],
            "replies": [],
        },
        "read_models": [
            {
                "id": "catalog_list",
                "method": "GET",
                "path": "/customer/catalog",
                "source": "GET /api/v1/catalog/products",
            }
        ],
    }
    data.update(overrides)
    return data


def test_load_valid_manifest(tmp_path: Path) -> None:
    path = tmp_path / "client-manifest.yaml"
    path.write_text(yaml.safe_dump(_manifest()), encoding="utf-8")

    manifest = load_manifest(path)

    assert isinstance(manifest, ClientManifest)
    assert manifest.name == "customer"
    assert manifest.role == "customer"
    assert manifest.kafka.produces[0].topic == "orders.commands.create.v1"


def test_missing_manifest_raises(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="not found"):
        load_manifest(tmp_path / "missing.yaml")


def test_replies_must_be_empty(tmp_path: Path) -> None:
    data = _manifest()
    data["kafka"] = {"produces": [], "subscribes": [], "replies": ["orders.replies.v1"]}
    path = tmp_path / "client-manifest.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ManifestError, match="replies"):
        load_manifest(path)


def test_duplicate_capability_rejected(tmp_path: Path) -> None:
    path = tmp_path / "client-manifest.yaml"
    path.write_text(
        yaml.safe_dump(_manifest(capabilities=["orders.order.create", "orders.order.create"])),
        encoding="utf-8",
    )

    with pytest.raises(ManifestError, match="unique"):
        load_manifest(path)


def test_invalid_read_model_source_rejected(tmp_path: Path) -> None:
    path = tmp_path / "client-manifest.yaml"
    path.write_text(
        yaml.safe_dump(
            _manifest(
                read_models=[
                    {
                        "id": "bad",
                        "method": "GET",
                        "path": "/bad",
                        "source": "POST /api/v1/orders",
                    }
                ]
            )
        ),
        encoding="utf-8",
    )

    with pytest.raises(ManifestError):
        load_manifest(path)
