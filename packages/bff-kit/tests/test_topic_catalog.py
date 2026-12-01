from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from bff_kit.manifest import ManifestError, load_manifest
from bff_kit.topics import DLQ_TOPICS, KNOWN_TOPICS, SOURCE_TOPICS, dlq_topic

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_known_topics_cover_dlq() -> None:
    assert {dlq_topic(topic) for topic in SOURCE_TOPICS} == DLQ_TOPICS
    assert not (SOURCE_TOPICS & DLQ_TOPICS)
    assert KNOWN_TOPICS == SOURCE_TOPICS | DLQ_TOPICS


@pytest.mark.parametrize(
    "manifest_path",
    sorted((REPO_ROOT / "clients").glob("*/client-manifest.yaml")),
    ids=lambda path: path.parent.name,
)
def test_client_manifests_load(manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)

    for binding in [*manifest.kafka.produces, *manifest.kafka.subscribes]:
        assert binding.topic in KNOWN_TOPICS


def test_unknown_topic_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "client-manifest.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": "customer",
                "version": "0.1.0",
                "role": "customer",
                "capabilities": ["orders.order.create"],
                "kafka": {
                    "produces": [
                        {
                            "topic": "orders.commands.nope.v1",
                            "type": "orders.commands.nope",
                        }
                    ],
                    "subscribes": [],
                    "replies": [],
                },
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ManifestError, match="unknown Kafka topic"):
        load_manifest(path)
