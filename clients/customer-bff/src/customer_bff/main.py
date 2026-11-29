"""Customer BFF entrypoint.

Runtime (health, manifest, Kafka producer, core HTTP client) comes from
``bff-kit``. Business endpoints are added in later phases.
"""

from pathlib import Path

from bff_kit import create_app
from customer_bff.catalog import router as catalog_router

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "client-manifest.yaml"

app = create_app(manifest_path=MANIFEST_PATH)
app.include_router(catalog_router)
