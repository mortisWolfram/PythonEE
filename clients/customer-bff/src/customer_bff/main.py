"""Customer BFF entrypoint.

Runtime (health, manifest, Kafka producer, core HTTP client) comes from
``bff-kit``. Catalog read endpoints, checkout and the realtime order-status
stream are wired here.
"""

from __future__ import annotations

from pathlib import Path

from bff_kit import create_app  # type: ignore[import-untyped]
from customer_bff.catalog import router as catalog_router
from customer_bff.orders import router as orders_router
from customer_bff.realtime import OrderStatusEventHandler, OrderStatusHub

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "client-manifest.yaml"

hub = OrderStatusHub()
handler = OrderStatusEventHandler(hub)

app = create_app(
    manifest_path=MANIFEST_PATH,
    subscribe_handlers={"orders.events.order-status-changed": handler},
)
app.state.order_status_hub = hub
app.include_router(catalog_router)
app.include_router(orders_router)
