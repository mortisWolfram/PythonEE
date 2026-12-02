"""E2E checkout through the customer BFF (Phase 3, T6).

Full stack, real infrastructure — no fakes anywhere:

* Postgres testcontainer + ``alembic upgrade head``;
* core HTTP (``core/src/main.py``) served by **uvicorn in a separate process**
  with ``DATABASE_URL`` / ``KAFKA_BOOTSTRAP_SERVERS`` pointing at the
  containers, so its consumers, outbox relay and read API all run for real;
* the customer BFF assembled exactly like ``customer_bff.main`` (bff-kit
  ``create_app`` + catalog/orders routers) and driven through ``TestClient``;
* a real Kafka reader waiting for ``orders.events.order-placed.v1``.

Scenario:

1. create a product over Kafka and read the **server-generated** id from the DB;
2. ``POST /customer/orders`` with an ``Idempotency-Key`` -> ``202`` with the
   deterministic ``orderId``;
3. the ``order-placed`` event carries catalog snapshots + delivery data;
4. exactly one ``orders`` row, one ``order_items`` row and one *published*
   outbox message;
5. a repeated POST with the same key answers the same ``orderId`` and
   produces no second order/event;
6. a direct Kafka re-publish of the same ``orderId`` with a **new**
   ``messageId`` (bypassing the consumer's messageId de-duplication) is
   swallowed by the handler's ``orderId`` de-duplication.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from bff_kit import (
    create_app,
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
)
from bff_kit.settings import BffSettings
from customer_bff.catalog import router as catalog_router
from customer_bff.orders import router as orders_router
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from testcontainers.community.kafka import KafkaContainer
from testcontainers.community.postgres import PostgresContainer

from modules.catalog.infrastructure.models import ProductModel
from modules.orders.infrastructure.models import OrderItemModel, OrderModel
from shared.config.settings import Settings
from shared.kafka.envelope import EventEnvelope
from shared.kafka.producer import KafkaProducer
from shared.kafka.serializer import JsonSerializer
from shared.outbox.model import OutboxMessage

pytestmark = pytest.mark.e2e

_CORE_DIR = Path(__file__).resolve().parents[2]  # .../core
_REPO_ROOT = Path(__file__).resolve().parents[3]
_MANIFEST_PATH = _REPO_ROOT / "clients" / "customer-bff" / "client-manifest.yaml"

_TOPICS: tuple[str, ...] = (
    "orders.commands.create.v1",
    "catalog.commands.create-product.v1",
    "orders.events.order-placed.v1",
)

_IDEMPOTENCY_KEY = "00000000-0000-4000-8000-0000000000e7"
_TENANT_ID = "tenant-1"
_USER_ID = "22222222-2222-4222-8222-222222222222"

_QUANTITY = 2
_UNIT_PRICE = "100.00"
_TOTAL_AMOUNT = {"amount": "200.00", "currency": "RUB"}

_SERIALIZER = JsonSerializer()

_EVENT_WAIT_TIMEOUT_S = 30.0
_QUIET_WINDOW_S = 3.0
_CORE_READY_TIMEOUT_S = 90.0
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


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _alembic_config() -> AlembicConfig:
    # ``alembic.ini`` lives in ``core/`` and uses relative paths; resolve
    # everything against the test file so the suite runs from any CWD.
    cfg = AlembicConfig(str(_CORE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_CORE_DIR / "alembic"))
    cfg.set_main_option("prepend_sys_path", str(_CORE_DIR / "src"))
    return cfg


def _run_alembic_upgrade() -> None:
    alembic_command.upgrade(_alembic_config(), "head")


def _spawn_core(*, port: int, env: dict[str, str]) -> subprocess.Popen[bytes]:
    """Start ``uvicorn main:app`` in a separate process (blocking, sync)."""
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
            "--no-access-log",
        ],
        cwd=str(_CORE_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def _ready_status(base_url: str) -> int | None:
    """Blocking ``GET /ready``; ``None`` when the socket is not up yet."""
    try:
        return httpx.get(f"{base_url}/ready", timeout=2.0).status_code
    except httpx.HTTPError:
        return None


def _stop_core(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)


async def _create_topics(bootstrap: str) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
    await admin.start()
    try:
        await admin.create_topics(
            [NewTopic(name=t, num_partitions=1, replication_factor=1) for t in _TOPICS]
        )
    except Exception:  # TopicAlreadyExistsError and races are both fine
        pass
    finally:
        await admin.close()


async def _publish_command(
    producer: KafkaProducer,
    *,
    topic: str,
    key: str,
    type_: str,
    payload: dict[str, Any],
    message_id: UUID | None = None,
    correlation_id: UUID | None = None,
    tenant_id: str | None = _TENANT_ID,
) -> EventEnvelope:
    envelope = EventEnvelope(
        message_id=message_id or uuid4(),
        correlation_id=correlation_id or uuid4(),
        causation_id=None,
        type=type_,
        version=1,
        timestamp=datetime.now(UTC),
        producer="e2e-bff",
        tenant_id=tenant_id,
        capabilities=[],
        payload=payload,
    )
    await producer.send(topic, key=key, envelope=envelope)
    return envelope


async def _drain_events(
    consumer: AIOKafkaConsumer, *, wait_s: float
) -> list[EventEnvelope]:
    """Read everything the topic yields for ``wait_s`` seconds."""
    events: list[EventEnvelope] = []
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=remaining)
        except TimeoutError:
            break
        events.append(_SERIALIZER.deserialize(msg.value))
    return events


async def _wait_placed_event(
    consumer: AIOKafkaConsumer, *, order_id: UUID
) -> EventEnvelope:
    deadline = time.monotonic() + _EVENT_WAIT_TIMEOUT_S
    while time.monotonic() < deadline:
        remaining = max(deadline - time.monotonic(), 0.1)
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=remaining)
        except TimeoutError:
            break
        envelope = _SERIALIZER.deserialize(msg.value)
        if (
            envelope.type == "orders.events.order-placed"
            and envelope.payload.get("orderId") == str(order_id)
        ):
            return envelope
    raise AssertionError(
        f"orders.events.order-placed for {order_id} not received "
        f"within {_EVENT_WAIT_TIMEOUT_S}s"
    )


async def _wait_product(
    db: async_sessionmaker[AsyncSession], *, seller_id: UUID
) -> ProductModel:
    deadline = time.monotonic() + _EVENT_WAIT_TIMEOUT_S
    while time.monotonic() < deadline:
        async with db() as session:
            row = (
                await session.execute(
                    select(ProductModel).where(ProductModel.seller_id == seller_id)
                )
            ).scalar_one_or_none()
        if row is not None:
            return row
        await asyncio.sleep(0.1)
    raise AssertionError("product row not created by the catalog consumer")


async def _wait_outbox_published(
    db: async_sessionmaker[AsyncSession], *, aggregate_id: str
) -> OutboxMessage:
    """The relay marks ``published_at`` *after* ``send`` returns, so poll."""
    deadline = time.monotonic() + _EVENT_WAIT_TIMEOUT_S
    while time.monotonic() < deadline:
        async with db() as session:
            row = (
                await session.execute(
                    select(OutboxMessage).where(
                        OutboxMessage.aggregate_id == aggregate_id
                    )
                )
            ).scalar_one_or_none()
        if row is not None and row.published_at is not None:
            return row
        await asyncio.sleep(0.1)
    raise AssertionError(f"outbox message for {aggregate_id} was never published")


async def _counts(
    db: async_sessionmaker[AsyncSession],
) -> tuple[int, int, int]:
    """``(orders, order_items, published outbox messages)``."""
    async with db() as session:
        orders = (
            await session.execute(select(func.count()).select_from(OrderModel))
        ).scalar_one()
        items = (
            await session.execute(select(func.count()).select_from(OrderItemModel))
        ).scalar_one()
        published = (
            await session.execute(
                select(func.count())
                .select_from(OutboxMessage)
                .where(OutboxMessage.published_at.is_not(None))
            )
        ).scalar_one()
    return int(orders), int(items), int(published)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def postgres_url(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    with PostgresContainer("postgres:16-alpine") as pg:
        url = pg.get_connection_url().replace(
            "postgresql+psycopg2", "postgresql+asyncpg"
        )
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "unused-for-migrations")
        await asyncio.to_thread(_run_alembic_upgrade)
        yield url


@pytest_asyncio.fixture
async def kafka_bootstrap() -> AsyncIterator[str]:
    with KafkaContainer("confluentinc/cp-kafka:7.6.1") as kafka:
        yield kafka.get_bootstrap_server()


@pytest_asyncio.fixture
async def topics(kafka_bootstrap: str) -> AsyncIterator[None]:
    await _create_topics(kafka_bootstrap)
    yield


@pytest_asyncio.fixture
async def db(postgres_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(postgres_url, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def core_base_url(
    postgres_url: str, kafka_bootstrap: str, topics: None
) -> AsyncIterator[str]:
    """Run the core HTTP API in a separate process and wait for ``/ready``."""
    port = _free_port()
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": postgres_url,
            "KAFKA_BOOTSTRAP_SERVERS": kafka_bootstrap,
            "KAFKA_GROUP_ID": f"e2e-core-{uuid4()}",
            "OUTBOX_POLL_INTERVAL_MS": "100",
            "LOG_LEVEL": "INFO",
        }
    )
    pythonpath = str(_CORE_DIR / "src")
    if env.get("PYTHONPATH"):
        pythonpath = f"{pythonpath}{os.pathsep}{env['PYTHONPATH']}"
    env["PYTHONPATH"] = pythonpath

    process = _spawn_core(port=port, env=env)

    output: list[str] = []

    def _drain() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            output.append(line.decode("utf-8", errors="replace"))

    threading.Thread(target=_drain, daemon=True).start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + _CORE_READY_TIMEOUT_S
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(
                    f"core exited with code {process.returncode}:\n"
                    f"{''.join(output)}"
                )
            if _ready_status(base_url) == 200:
                break
            await asyncio.sleep(0.5)
        else:
            raise AssertionError(
                f"core /ready was not green after {_CORE_READY_TIMEOUT_S}s:\n"
                f"{''.join(output)}"
            )

        # Give the five consumer tasks a moment to join their groups.
        await asyncio.sleep(_STARTUP_GRACE_S)
        yield base_url
    finally:
        _stop_core(process)


@pytest_asyncio.fixture
async def producer(
    postgres_url: str, kafka_bootstrap: str, topics: None
) -> AsyncIterator[KafkaProducer]:
    settings = Settings(
        database_url=postgres_url,
        kafka_bootstrap_servers=kafka_bootstrap,
        kafka_group_id=f"e2e-bff-producer-{uuid4()}",
    )
    p = KafkaProducer.from_settings(settings)
    await p.start()
    try:
        yield p
    finally:
        await p.stop()


@pytest_asyncio.fixture
async def reader(
    kafka_bootstrap: str, topics: None
) -> AsyncIterator[AIOKafkaConsumer]:
    consumer = AIOKafkaConsumer(
        "orders.events.order-placed.v1",
        bootstrap_servers=kafka_bootstrap,
        group_id=f"e2e-bff-reader-{uuid4()}",
        enable_auto_commit=True,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    try:
        yield consumer
    finally:
        await consumer.stop()


@pytest_asyncio.fixture
async def bff(core_base_url: str, kafka_bootstrap: str) -> AsyncIterator[TestClient]:
    """Customer BFF wired to the real core HTTP API and the real Kafka.

    Built the same way as ``customer_bff.main`` but with explicit settings so
    nothing depends on ambient ``BFF_*`` environment variables.
    """
    settings = BffSettings(
        service_name="customer",
        core_api_url=core_base_url,
        core_api_timeout_s=5.0,
        core_api_retries=1,
        kafka_bootstrap_servers=kafka_bootstrap,
        log_level="INFO",
    )
    app = create_app(settings=settings, manifest_path=_MANIFEST_PATH)
    app.include_router(catalog_router)
    app.include_router(orders_router)

    # ``TestClient`` runs the lifespan (Kafka producer startup) in its own
    # blocking portal, so entering it from this coroutine is safe.
    with TestClient(app) as client:
        yield client


def _checkout_body(product_id: UUID) -> dict[str, Any]:
    return {
        "items": [{"productId": str(product_id), "quantity": _QUANTITY}],
        "deliveryAddress": dict(DELIVERY_ADDRESS),
        "recipient": dict(RECIPIENT),
    }


def _checkout_headers() -> dict[str, str]:
    return {
        "Idempotency-Key": _IDEMPOTENCY_KEY,
        "X-User-Id": _USER_ID,
        "X-User-Role": "customer",
        "X-Tenant-Id": _TENANT_ID,
    }


# ---------------------------------------------------------------------------
# the test
# ---------------------------------------------------------------------------


async def test_checkout_via_customer_bff(
    bff: TestClient,
    producer: KafkaProducer,
    reader: AIOKafkaConsumer,
    db: async_sessionmaker[AsyncSession],
) -> None:
    seller_id = uuid4()
    message_id = message_id_from_idempotency_key(_IDEMPOTENCY_KEY)
    expected_order_id = order_id_from_idempotency_key(message_id)

    # ---- 1: create a product over Kafka; read the server-generated id ------
    # The command payload carries no ``productId``: ``Product.create`` always
    # generates the id on the server (see test_order_flow.py, step 1).
    await _publish_command(
        producer,
        topic="catalog.commands.create-product.v1",
        key=str(uuid4()),  # partition key only
        type_="catalog.commands.create-product",
        payload={
            "sellerId": str(seller_id),
            "name": "Widget",
            "price": _UNIT_PRICE,
            "quantity": 10,
        },
    )
    product = await _wait_product(db, seller_id=seller_id)
    assert product.name == "Widget"
    assert str(product.price_amount) == _UNIT_PRICE
    assert product.tenant_id == _TENANT_ID
    product_id: UUID = product.id

    # ---- 2: the BFF can reach the core read API ---------------------------
    ready = bff.get("/ready")
    assert ready.status_code == 200, ready.text

    # ---- 3: checkout through the BFF --------------------------------------
    response = bff.post(
        "/customer/orders", headers=_checkout_headers(), json=_checkout_body(product_id)
    )

    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["orderId"] == str(expected_order_id)
    assert accepted["status"] == "new"
    assert accepted["statusUrl"] == f"/customer/orders/{expected_order_id}"

    # ---- 4: the order-placed event ----------------------------------------
    placed = await _wait_placed_event(reader, order_id=expected_order_id)
    assert placed.type == "orders.events.order-placed"
    assert placed.producer == "core.orders"
    assert placed.tenant_id == _TENANT_ID
    # causationId is the command messageId derived from the Idempotency-Key.
    assert placed.causation_id == message_id
    assert placed.correlation_id is not None

    payload = placed.payload
    assert payload["orderId"] == str(expected_order_id)
    assert payload["customerId"] == _USER_ID
    assert payload["totalAmount"] == _TOTAL_AMOUNT
    assert payload["deliveryAddress"] == DELIVERY_ADDRESS
    assert payload["recipient"] == RECIPIENT
    assert "comment" not in payload  # no comment was supplied

    (item,) = payload["items"]
    assert item["productId"] == str(product_id)
    assert item["sellerId"] == str(seller_id)
    assert item["name"] == "Widget"
    assert item["quantity"] == _QUANTITY
    assert item["unitPrice"] == {"amount": _UNIT_PRICE, "currency": "RUB"}

    # ---- 5: one order, one item, outbox message published ------------------
    outbox = await _wait_outbox_published(db, aggregate_id=str(expected_order_id))
    assert outbox.topic == "orders.events.order-placed.v1"
    assert outbox.event_type == "orders.events.order-placed"
    # ``OutboxMessage.payload`` is the envelope dumped with ``mode="json"``
    # *without* aliases, hence snake_case keys; the relay re-validates it.
    assert outbox.attempts == 0  # no publish failure was recorded
    assert outbox.payload["message_id"] == str(placed.message_id)
    assert outbox.payload["causation_id"] == str(message_id)
    assert outbox.payload["type"] == "orders.events.order-placed"
    assert outbox.payload["producer"] == "core.orders"

    async with db() as session:
        order = (
            await session.execute(
                select(OrderModel).where(OrderModel.id == expected_order_id)
            )
        ).scalar_one()
        order_items = (
            (
                await session.execute(
                    select(OrderItemModel).where(
                        OrderItemModel.order_id == expected_order_id
                    )
                )
            )
            .scalars()
            .all()
        )

    assert order.customer_id == UUID(_USER_ID)
    assert order.tenant_id == _TENANT_ID
    assert order.status == "created"
    assert order.delivery_address == DELIVERY_ADDRESS
    assert order.recipient == RECIPIENT
    assert order.comment is None
    assert str(order.total_amount) == "200.00"
    assert order.total_currency == "RUB"

    (order_item,) = order_items
    assert order_item.product_id == product_id
    assert order_item.seller_id == seller_id
    assert order_item.name == "Widget"
    assert order_item.quantity == _QUANTITY
    assert str(order_item.unit_price_amount) == _UNIT_PRICE
    assert order_item.unit_price_currency == "RUB"
    assert order_item.shipped is False

    assert await _counts(db) == (1, 1, 1)

    # ---- 6: the same Idempotency-Key is a no-op ----------------------------
    repeat = bff.post(
        "/customer/orders", headers=_checkout_headers(), json=_checkout_body(product_id)
    )
    assert repeat.status_code == 202, repeat.text
    assert repeat.json()["orderId"] == str(expected_order_id)

    quiet = await _drain_events(reader, wait_s=_QUIET_WINDOW_S)
    assert not any(
        e.type == "orders.events.order-placed" for e in quiet
    ), "repeated Idempotency-Key produced a duplicate order-placed event"
    assert await _counts(db) == (1, 1, 1)

    # ---- 7: same orderId, *new* messageId straight into Kafka --------------
    # This bypasses the consumer's messageId de-duplication on purpose: only
    # the handler's orderId de-duplication may stop the second order.
    await _publish_command(
        producer,
        topic="orders.commands.create.v1",
        key=str(expected_order_id),
        type_="orders.commands.create",
        message_id=uuid4(),
        payload={
            "orderId": str(expected_order_id),
            "customerId": _USER_ID,
            "items": [{"productId": str(product_id), "quantity": _QUANTITY}],
            "deliveryAddress": dict(DELIVERY_ADDRESS),
            "recipient": dict(RECIPIENT),
        },
    )

    quiet = await _drain_events(reader, wait_s=_QUIET_WINDOW_S)
    assert not any(
        e.type == "orders.events.order-placed" for e in quiet
    ), "orderId de-duplication was bypassed by a fresh messageId"
    assert await _counts(db) == (1, 1, 1)
