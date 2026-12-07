"""Courier BFF entrypoint.

Runtime (health, manifest, Kafka producer, core HTTP client) comes from
``bff-kit``. Courier delivery read endpoints and the mark-delivered write
endpoint are wired here.
"""

from pathlib import Path

from bff_kit import create_app
from courier_bff.deliveries import router as deliveries_router

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "client-manifest.yaml"

app = create_app(manifest_path=MANIFEST_PATH)
app.include_router(deliveries_router)
