"""Customer BFF entrypoint.

Runtime (health, manifest, Kafka producer, core HTTP client) comes from
``bff-kit``. Catalog read endpoints and the checkout write endpoint are
wired here.
"""

from pathlib import Path

from bff_kit import create_app
from customer_bff.catalog import router as catalog_router
from customer_bff.orders import router as orders_router

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "client-manifest.yaml"

app = create_app(manifest_path=MANIFEST_PATH)
app.include_router(catalog_router)
app.include_router(orders_router)
