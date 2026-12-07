"""Seller BFF entrypoint.

Runtime (health, manifest, Kafka producer, core HTTP client) comes from
``bff-kit``. Seller order read endpoints and the shipping write endpoint are
wired here.
"""

from pathlib import Path

from bff_kit import create_app
from seller_bff.orders import router as orders_router

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "client-manifest.yaml"

app = create_app(manifest_path=MANIFEST_PATH)
app.include_router(orders_router)
