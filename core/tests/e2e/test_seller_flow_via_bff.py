"""E2E seller flow through the seller BFF (R5).

Full stack, real infrastructure — no fakes anywhere:

* Postgres testcontainer + ``alembic upgrade head``;
* core consumers / outbox relay started by ``Container.start()``;
* the core read API served **in-process** (``httpx.ASGITransport``) with the
  real ``Container`` handlers on ``app.state``;
* the seller BFF assembled exactly like ``seller_bff.main`` (bff-kit
  manifest + ``CoreClient`` + Kafka producer) and driven through an
  ``AsyncClient`` over ASGI;
* a real Kafka reader waiting for events and the ship DLQ.

Scenario:

1. two products (one per seller) and three orders over Kafka: one shared
   order with items of **two** sellers plus one order per seller;
2. ``GET /seller/orders`` as seller A → only his orders, no customer PII;
   the same for seller B;
3. ``POST /seller/orders/{id}/ship`` by A → ``202``, then
   ``orders.events.order-shipped.v1`` + ``orders.events.order-status-changed.v1``
   and ``version = 2`` in the DB;
4. a repeat ship with a **new** ``Idempotency-Key`` → ``202`` from the BFF,
   but ``CannotShipOrder`` is forwarded to the DLQ: no new events, status and
   version unchanged;
5. seller B shipping A's order → ``403`` on preflight, nothing published.

.. note::
   Docker is unavailable in the authoring environment (``docker version``
   cannot connect to ``npipe:////./pipe/dockerDesktopLinuxEngine``), so this
   file is collect-only verified; running it requires Docker.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from bff_kit import (  # type: ignore[import-untyped]
    CoreClient,
    load_manifest,
    message_id_from_idempotency_key,
)
from bff_kit.errors import (  # type: ignore[import-untyped]
    install_error_handlers as install_bff_error_handlers,
)
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from seller_bff.orders import (  # type: ignore[import-untyped]
    router as seller_orders_router,
)
from sqlalchemy import select
from testcontainers.community.kafka import KafkaContainer
from testcontainers.community.postgres import PostgresContainer

from container import Container, build_container
from modules.catalog.infrastructure.models import ProductModel
from modules.notifications.application.sink import InMemorySink
from modules.orders.infrastructure.models import OrderModel
from modules.orders.presentation.http import router as orders_http_router
from shared.config.settings import Settings
from shared.http.errors import install_error_handlers as install_core_error_handlers
from shared.kafka.envelope import EventEnvelope
from shared.kafka.producer import KafkaProducer
from shared.kafka.serializer import JsonSerializer

pytestmark = pytest.mark.e2e

_SERIALIZER = JsonSerializer()

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CORE_DIR = Path(__file__).resolve().parents[2]  # .../core
_MANIFEST_PATH = _REPO_ROOT / "clients" / "seller-bff" / "client-manifest.yaml"

_TENANT_ID = "tenant-1"

_TOPICS: tuple[str, ...] = (
    "orders.commands.create.v1",
    "orders.commands.ship.v1",
    "orders.commands.ship.v1.dlq.v1",
    "catalog.commands.create-product.v1",
    "orders.events.order-placed.v1",
    "orders.events.order-shipped.v1",
    "orders.events.order-status-changed.v1",
)
_SHIP_COMMAND_TOPIC = "orders.commands.ship.v1"
_SHIP_DLQ_TOPIC = "orders.commands.ship.v1.dlq.v1"
_EVENT_TOPICS = frozenset(
    {
        "orders.events.order-placed.v1",
        "orders.events.order-shipped.v1",
        "orders.events.order-status-changed.v1",
    }
)

_SHIP_KEY = "00000000-0000-4000-8000-000000000051"
_SHIP_KEY_REPEAT = "00000000-0000-4000-8000-000000000052"
_SHIP_KEY_FOREIGN = "00000000-0000-4000-8000-000000000053"

_EVENT_WAIT_TIMEOUT_S = 30.0
_QUIET_WINDOW_S = 3.0
_DB_WAIT_TIMEOUT_S = 10.0
_STARTUP_GRACE_S = 2.0

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}

SELLER_ORDER_KEYS = {
    "orderId",
    "status",
    "items",
    "createdAt",
    "shippedAt",
    "deliveredAt",
    "version",
}
SELLER_ITEM_KEYS = {"productId", "name", "quantity", "unitPrice", "shipped"}
CUSTOMER_PII_KEYS = {"customerId", "deliveryAddress", "recipient", "totalAmount"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def _publish_command(
    producer: KafkaProducer,
    *,
    topic: str,
    key: str,
    type_: str,
    payload: dict[str, Any],
    tenant_id: str | None = _TENANT_ID,
) -> EventEnvelope:
    envelope = EventEnvelope(
        message_id=uuid4(),
        correlation_id=uuid4(),
        causation_id=None,
        type=type_,
        version=1,
        timestamp=datetime.now(UTC),
        producer="e2e-seller-bff",
        tenant_id=tenant_id,
        capabilities=[],
        payload=payload,
    )
    await producer.send(topic, key=key, envelope=envelope)
    return envelope


async def _wait_for_message(
    consumer: AIOKafkaConsumer,
    *,
    predicate: Callable[[str, EventEnvelope], bool],
    wait_s: float,
    description: str,
) -> EventEnvelope:
    """Consume until ``(topic, envelope)`` matches; raise afterwards."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=remaining)
        except TimeoutError:
            break
        envelope = _SERIALIZER.deserialize(msg.value)
        if predicate(msg.topic, envelope):
            return envelope
    raise AssertionError(f"{description} not received within {wait_s}s")


async def _wait_for_messages(
    consumer: AIOKafkaConsumer,
    *,
    wanted: set[str],
    predicate: Callable[[str, EventEnvelope], bool],
    wait_s: float,
    description: str,
) -> dict[str, EventEnvelope]:
    """Collect one envelope per wanted type, ignoring everything else."""
    found: dict[str, EventEnvelope] = {}
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and len(found) < len(wanted):
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=remaining)
        except TimeoutError:
            break
        envelope = _SERIALIZER.deserialize(msg.value)
        if envelope.type in wanted and predicate(msg.topic, envelope):
            found[envelope.type] = envelope
    missing = sorted(wanted - set(found))
    if missing:
        raise AssertionError(
            f"{description}: {missing} not received within {wait_s}s"
        )
    return found


async def _drain(
    consumer: AIOKafkaConsumer,
    *,
    wait_s: float,
) -> list[tuple[str, EventEnvelope]]:
    """Read everything Kafka yields for ``wait_s`` seconds."""
    collected: list[tuple[str, EventEnvelope]] = []
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=remaining)
        except TimeoutError:
            break
        collected.append((msg.topic, _SERIALIZER.deserialize(msg.value)))
    return collected


async def _wait_db(
    container: Container,
    *,
    check: Callable[[Any], bool],
    model: type[Any],
    wait_s: float = _DB_WAIT_TIMEOUT_S,
) -> Any:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        async with container.session_factory() as session:
            rows: list[Any] = list(
                (await session.execute(select(model))).scalars().all()
            )
        for row in rows:
            if check(row):
                return row
        await asyncio.sleep(0.1)
    raise AssertionError(f"{model.__name__} row not found within {wait_s}s")


async def _order_row(container: Container, order_id: UUID) -> OrderModel:
    async with container.session_factory() as session:
        return (
            await session.execute(select(OrderModel).where(OrderModel.id == order_id))
        ).scalar_one()


async def _create_topics(bootstrap: str) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
    await admin.start()
    try:
        await admin.create_topics(
            [NewTopic(name=t, num_partitions=1, replication_factor=1) for t in _TOPICS]
        )
    except TopicAlreadyExistsError:
        pass
    finally:
        await admin.close()


def _alembic_config() -> AlembicConfig:
    # ``alembic.ini`` lives in ``core/`` and uses relative paths; resolve
    # everything against the test file so the suite is runnable from any CWD.
    cfg = AlembicConfig(str(_CORE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_CORE_DIR / "alembic"))
    cfg.set_main_option("prepend_sys_path", str(_CORE_DIR / "src"))
    return cfg


def _run_alembic_upgrade() -> None:
    alembic_command.upgrade(_alembic_config(), "head")


def _seller_headers(user_id: UUID) -> dict[str, str]:
    return {
        "X-User-Id": str(user_id),
        "X-User-Role": "seller",
        "X-Tenant-Id": _TENANT_ID,
    }


# ---------------------------------------------------------------------------
# fixtures (pattern copied from test_order_flow.py)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def postgres_url(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    with PostgresContainer("postgres:16-alpine") as pg:
        raw = pg.get_connection_url()
        url = raw.replace("postgresql+psycopg2", "postgresql+asyncpg")

        # ``alembic/env.py`` calls ``asyncio.run(...)`` internally, which fails
        # from within an already-running event loop (pytest-asyncio). Offload
        # the migration to a worker thread — there is no running loop there.
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "unused-for-migrations")
        await asyncio.to_thread(_run_alembic_upgrade)

        yield url


@pytest_asyncio.fixture
async def kafka_bootstrap() -> AsyncIterator[str]:
    with KafkaContainer("confluentinc/cp-kafka:7.6.1") as kafka:
        yield kafka.get_bootstrap_server()


@pytest_asyncio.fixture
async def settings(postgres_url: str, kafka_bootstrap: str) -> Settings:
    return Settings(
        database_url=postgres_url,
        kafka_bootstrap_servers=kafka_bootstrap,
        kafka_group_id=f"e2e-seller-{uuid4()}",
        schema_registry_url=None,
        log_level="INFO",
        outbox_poll_interval_ms=100,
    )


@pytest_asyncio.fixture
async def sink() -> InMemorySink:
    return InMemorySink()


@pytest_asyncio.fixture
async def kafka_topics(settings: Settings) -> AsyncIterator[None]:
    await _create_topics(settings.kafka_bootstrap_servers)
    yield


@pytest_asyncio.fixture
async def container(
    settings: Settings, sink: InMemorySink, kafka_topics: None
) -> AsyncIterator[Container]:
    c = build_container(settings, sink=sink)
    await c.start()
    # ``Container.start()`` creates consumer tasks asynchronously; give
    # aiokafka a moment to join consumer groups before publishing.
    await asyncio.sleep(_STARTUP_GRACE_S)
    try:
        yield c
    finally:
        await c.stop()


@pytest_asyncio.fixture
async def producer(
    settings: Settings, kafka_topics: None
) -> AsyncIterator[KafkaProducer]:
    p = KafkaProducer.from_settings(settings)
    await p.start()
    try:
        yield p
    finally:
        await p.stop()


@pytest_asyncio.fixture
async def reader(
    settings: Settings, kafka_topics: None
) -> AsyncIterator[AIOKafkaConsumer]:
    consumer = AIOKafkaConsumer(
        *_TOPICS,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=f"e2e-seller-reader-{uuid4()}",
        enable_auto_commit=True,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    try:
        yield consumer
    finally:
        await consumer.stop()


@pytest_asyncio.fixture
async def seller_client(
    container: Container,
    producer: KafkaProducer,
) -> AsyncIterator[AsyncClient]:
    """Seller BFF wired to the in-process core read API and real Kafka.

    Assembled the same way as ``seller_bff.main``: bff-kit manifest +
    ``CoreClient`` + command producer, with the core router served over
    ``ASGITransport`` instead of a network socket.
    """
    core_app = FastAPI()
    core_app.state.container = container
    core_app.include_router(orders_http_router)
    install_core_error_handlers(core_app)

    seller_app = FastAPI()
    seller_app.state.manifest = load_manifest(_MANIFEST_PATH)
    seller_app.state.core = CoreClient(
        "http://core",
        transport=ASGITransport(app=core_app),
    )
    seller_app.state.producer = producer
    install_bff_error_handlers(seller_app)
    seller_app.include_router(seller_orders_router)

    transport = ASGITransport(app=seller_app)
    async with AsyncClient(transport=transport, base_url="http://seller") as client:
        yield client


# ---------------------------------------------------------------------------
# scenario helpers
# ---------------------------------------------------------------------------


async def _create_product(
    container: Container,
    producer: KafkaProducer,
    *,
    seller_id: UUID,
    name: str,
) -> UUID:
    await _publish_command(
        producer,
        topic="catalog.commands.create-product.v1",
        key=str(uuid4()),  # partition key only
        type_="catalog.commands.create-product",
        payload={
            "sellerId": str(seller_id),
            "name": name,
            "price": "100.00",
            "quantity": 10,
        },
    )
    product = await _wait_db(
        container,
        model=ProductModel,
        check=lambda row: row.seller_id == seller_id and row.name == name,
    )
    return cast(UUID, product.id)


async def _create_order(
    producer: KafkaProducer,
    *,
    order_id: UUID,
    customer_id: UUID,
    product_ids: tuple[UUID, ...],
) -> None:
    await _publish_command(
        producer,
        topic="orders.commands.create.v1",
        key=str(customer_id),
        type_="orders.commands.create",
        payload={
            "orderId": str(order_id),
            "customerId": str(customer_id),
            "items": [
                {"productId": str(product_id), "quantity": 1}
                for product_id in product_ids
            ],
            "deliveryAddress": dict(DELIVERY_ADDRESS),
            "recipient": dict(RECIPIENT),
        },
    )


async def _wait_placed(reader: AIOKafkaConsumer, *, order_id: UUID) -> EventEnvelope:
    return await _wait_for_message(
        reader,
        predicate=lambda topic, envelope: (
            topic == "orders.events.order-placed.v1"
            and envelope.type == "orders.events.order-placed"
            and envelope.payload.get("orderId") == str(order_id)
        ),
        wait_s=_EVENT_WAIT_TIMEOUT_S,
        description=f"order-placed for {order_id}",
    )


# ---------------------------------------------------------------------------
# the test
# ---------------------------------------------------------------------------


async def test_seller_flow_via_bff(
    container: Container,
    producer: KafkaProducer,
    reader: AIOKafkaConsumer,
    seller_client: AsyncClient,
) -> None:
    seller_a = uuid4()
    seller_b = uuid4()
    customer = uuid4()
    other_customer = uuid4()

    # ---- 1: two products, one per seller -----------------------------------
    product_a = await _create_product(
        container, producer, seller_id=seller_a, name="Widget"
    )
    product_b = await _create_product(
        container, producer, seller_id=seller_b, name="Gadget"
    )

    # ---- 2: one shared order (two sellers) + one order per seller ----------
    shared_id = uuid4()
    a_only_id = uuid4()
    b_only_id = uuid4()

    await _create_order(
        producer,
        order_id=shared_id,
        customer_id=customer,
        product_ids=(product_a, product_b),
    )
    await _wait_placed(reader, order_id=shared_id)

    await _create_order(
        producer,
        order_id=a_only_id,
        customer_id=other_customer,
        product_ids=(product_a,),
    )
    await _wait_placed(reader, order_id=a_only_id)

    await _create_order(
        producer,
        order_id=b_only_id,
        customer_id=other_customer,
        product_ids=(product_b,),
    )
    await _wait_placed(reader, order_id=b_only_id)

    # ---- 3: seller lists through the BFF -----------------------------------
    resp_a = await seller_client.get(
        "/seller/orders",
        headers=_seller_headers(seller_a),
    )
    assert resp_a.status_code == 200, resp_a.text
    body_a = resp_a.json()

    resp_b = await seller_client.get(
        "/seller/orders",
        headers=_seller_headers(seller_b),
    )
    assert resp_b.status_code == 200, resp_b.text
    body_b = resp_b.json()

    # Each seller sees only the orders that contain his own items.
    assert {order["orderId"] for order in body_a["items"]} == {
        str(shared_id),
        str(a_only_id),
    }
    assert body_a["total"] == 2
    assert {order["orderId"] for order in body_b["items"]} == {
        str(shared_id),
        str(b_only_id),
    }
    assert body_b["total"] == 2

    # No PII, no order total; an item carries no sellerId.
    for order in [*body_a["items"], *body_b["items"]]:
        assert set(order) == SELLER_ORDER_KEYS
        assert CUSTOMER_PII_KEYS.isdisjoint(order)
        for item in order["items"]:
            assert set(item) == SELLER_ITEM_KEYS

    # A role outside the manifest is rejected.
    wrong_role = await seller_client.get(
        "/seller/orders",
        headers={
            "X-User-Id": str(customer),
            "X-User-Role": "customer",
            "X-Tenant-Id": _TENANT_ID,
        },
    )
    assert wrong_role.status_code == 403

    # ---- 4: ship by seller A ----------------------------------------------
    # Edge: without an Idempotency-Key nothing is published at all.
    missing_key = await seller_client.post(
        f"/seller/orders/{shared_id}/ship",
        headers=_seller_headers(seller_a),
    )
    assert missing_key.status_code == 400, missing_key.text

    ship = await seller_client.post(
        f"/seller/orders/{shared_id}/ship",
        headers={**_seller_headers(seller_a), "Idempotency-Key": _SHIP_KEY},
    )
    assert ship.status_code == 202, ship.text
    accepted = ship.json()
    assert accepted["orderId"] == str(shared_id)
    assert accepted["statusUrl"] == f"/seller/orders/{shared_id}"

    ship_events = await _wait_for_messages(
        reader,
        wanted={
            "orders.events.order-shipped",
            "orders.events.order-status-changed",
        },
        predicate=lambda topic, envelope: (
            topic in _EVENT_TOPICS
            and envelope.payload.get("orderId") == str(shared_id)
        ),
        wait_s=_EVENT_WAIT_TIMEOUT_S,
        description="ship events for the shared order",
    )
    shipped = ship_events["orders.events.order-shipped"]
    assert shipped.causation_id == message_id_from_idempotency_key(_SHIP_KEY)

    changed = ship_events["orders.events.order-status-changed"]
    assert changed.causation_id == message_id_from_idempotency_key(_SHIP_KEY)
    assert changed.payload["fromStatus"] == "new"
    assert changed.payload["toStatus"] == "partially_shipped"
    assert changed.payload["version"] == 2

    # A shipped only his own items: partially shipped, version = 2.
    row = await _wait_db(
        container,
        model=OrderModel,
        check=lambda r: r.id == shared_id and r.status == "partially_shipped",
    )
    assert row.version == 2
    # ADR-0006: ``shipped_at`` is set only once the whole order is shipped;
    # a partial shipment leaves it ``NULL``.
    assert row.shipped_at is None

    # ---- 5: repeat ship with a *new* key → 202, but CannotShipOrder → DLQ --
    repeat = await seller_client.post(
        f"/seller/orders/{shared_id}/ship",
        headers={**_seller_headers(seller_a), "Idempotency-Key": _SHIP_KEY_REPEAT},
    )
    assert repeat.status_code == 202, repeat.text

    dlq_message = await _wait_for_message(
        reader,
        predicate=lambda topic, envelope: (
            topic == _SHIP_DLQ_TOPIC
            and envelope.type == "orders.commands.ship"
            and envelope.payload.get("orderId") == str(shared_id)
        ),
        wait_s=_EVENT_WAIT_TIMEOUT_S,
        description="CannotShipOrder forwarded to the ship DLQ",
    )
    assert dlq_message.message_id == message_id_from_idempotency_key(_SHIP_KEY_REPEAT)

    quiet = await _drain(reader, wait_s=_QUIET_WINDOW_S)
    assert not any(
        topic in _EVENT_TOPICS and envelope.payload.get("orderId") == str(shared_id)
        for topic, envelope in quiet
    ), "повторная отгрузка не должна порождать событий"

    row = await _order_row(container, shared_id)
    assert row.status == "partially_shipped"
    assert row.version == 2

    # ---- 6: seller B shipping A's order → 403 on preflight -----------------
    forbidden = await seller_client.post(
        f"/seller/orders/{a_only_id}/ship",
        headers={**_seller_headers(seller_b), "Idempotency-Key": _SHIP_KEY_FOREIGN},
    )
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.headers["content-type"].startswith("application/problem+json")

    quiet = await _drain(reader, wait_s=_QUIET_WINDOW_S)
    assert not any(
        topic == _SHIP_COMMAND_TOPIC
        and envelope.payload.get("orderId") == str(a_only_id)
        for topic, envelope in quiet
    ), "403 на preflight не должен публиковать команду"
    assert not any(
        topic in _EVENT_TOPICS and envelope.payload.get("orderId") == str(a_only_id)
        for topic, envelope in quiet
    ), "отклонённая отгрузка не должна порождать событий"

    row = await _order_row(container, a_only_id)
    assert row.status == "created"
    assert row.version == 1
