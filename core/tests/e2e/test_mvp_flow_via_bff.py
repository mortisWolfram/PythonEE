"""One end-to-end MVP scenario through all three BFFs (Phase 7).

Full stack, real infrastructure вЂ” no fakes anywhere:

* Postgres testcontainer + ``alembic upgrade head`` + ``seed_from_url``
  (demo customer/seller/courier and products);
* core served by **uvicorn in a separate process** (``main:app``) with real
  consumers, outbox relay and the delivery assignment sweeper;
* the customer, seller and courier BFFs each served by **uvicorn in a separate
  process** (``<service>_bff.main:app``), wired to the core HTTP API and Kafka;
* a real ``httpx`` SSE client reading ``GET /customer/orders/{id}/stream``.

Scenario:

1. customer sees the seeded product in ``GET /customer/catalog``;
2. ``POST /customer/orders`` with an ``Idempotency-Key`` -> ``202 orderId``;
   polling the order yields ``new`` and the SSE stream opens with a ``new``
   snapshot (version 1);
3. seller lists the order, ships it -> ``202``; polling yields ``shipped`` and
   the SSE stream delivers a ``shipped`` frame (version 2, from ``new``);
4. a reconnect with ``Last-Event-ID: 1`` gets a fresh ``shipped`` snapshot
   (catch-up) and then receives the live ``delivered`` frame;
5. the core sweeper/consumer auto-assigns the seeded courier; a foreign
   courier is rejected with ``403``; the assigned courier marks the delivery
   delivered -> ``202``; polling yields ``delivered`` (version 3) and the SSE
   stream delivers a ``delivered`` frame (version 3, from ``shipped``);
6. a reconnect with ``Last-Event-ID: 3`` produces **no** duplicate snapshot;
7. a foreign customer cannot read the order (``403``/``404``).

The status stream is consumed with a bounded queue and a per-wait deadline, so
no fixed ``sleep`` decides whether the assertion passes. A short bounded wait
only guards the Kafka consumer-group join (see ``_wait_customer_consumer``).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from testcontainers.community.kafka import KafkaContainer
from testcontainers.community.postgres import PostgresContainer

from modules.delivery.infrastructure.models import DeliveryModel
from modules.orders.infrastructure.models import OrderModel
from shared.demo.seed import (
    COURIER_ID,
    CUSTOMER_ID,
    PRODUCT_IDS,
    SELLER_ID,
    seed_from_url,
)

pytestmark = pytest.mark.e2e

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CORE_DIR = Path(__file__).resolve().parents[2]

_CUSTOMER_MANIFEST = _REPO_ROOT / "clients" / "customer-bff" / "client-manifest.yaml"
_SELLER_MANIFEST = _REPO_ROOT / "clients" / "seller-bff" / "client-manifest.yaml"
_COURIER_MANIFEST = _REPO_ROOT / "clients" / "courier-bff" / "client-manifest.yaml"

_TOPICS: tuple[str, ...] = (
    "orders.commands.create.v1",
    "orders.commands.ship.v1",
    "orders.commands.ship.v1.dlq.v1",
    "catalog.commands.create-product.v1",
    "orders.events.order-placed.v1",
    "orders.events.order-shipped.v1",
    "orders.events.order-status-changed.v1",
    "delivery.commands.mark-delivered.v1",
    "delivery.commands.mark-delivered.v1.dlq.v1",
    "delivery.events.delivery-assigned.v1",
    "delivery.events.delivery-completed.v1",
)

_TENANT_ID = "tenant-1"

# Deterministic UUIDs: retries within one run stay idempotent.
_CHECKOUT_KEY = "00000000-0000-4000-8000-0000000007a1"
_SHIP_KEY = "00000000-0000-4000-8000-0000000007a2"
_DELIVERY_KEY = "00000000-0000-4000-8000-0000000007a3"
_FOREIGN_DELIVERY_KEY = "00000000-0000-4000-8000-0000000007a4"

_FOREIGN_CUSTOMER_ID = UUID("99999999-9999-4999-8999-999999999999")
_FOREIGN_COURIER_ID = UUID("88888888-8888-4888-8888-888888888888")

_QUANTITY = 2
_UNIT_PRICE = {"amount": "100.00", "currency": "RUB"}

_CORE_READY_TIMEOUT_S = 120.0
_BFF_READY_TIMEOUT_S = 60.0
_STARTUP_GRACE_S = 2.0
_HTTP_WAIT_TIMEOUT_S = 30.0
_SSE_OPEN_TIMEOUT_S = 15.0
_SSE_EVENT_TIMEOUT_S = 30.0
_SSE_QUIET_WINDOW_S = 1.5
_POLL_INTERVAL_S = 0.2

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}

_ABSENT = object()


# ---------------------------------------------------------------------------
# customer / seller / courier headers
# ---------------------------------------------------------------------------


def _headers(user_id: UUID, role: str) -> dict[str, str]:
    return {
        "X-User-Id": str(user_id),
        "X-User-Role": role,
        "X-Tenant-Id": _TENANT_ID,
    }


def _customer_headers(user_id: UUID = CUSTOMER_ID) -> dict[str, str]:
    return _headers(user_id, "customer")


def _seller_headers() -> dict[str, str]:
    return _headers(SELLER_ID, "seller")


def _courier_headers(user_id: UUID = COURIER_ID) -> dict[str, str]:
    return _headers(user_id, "courier")


# ---------------------------------------------------------------------------
# process helpers
# ---------------------------------------------------------------------------


@dataclass
class _Process:
    name: str
    process: subprocess.Popen[str]
    base_url: str = ""
    output: list[str] = field(default_factory=list)

    def dump(self) -> str:
        return "".join(self.output)


def _spawn_uvicorn(
    *,
    name: str,
    module: str,
    port: int,
    cwd: Path,
    env: dict[str, str],
) -> _Process:
    """Start ``uvicorn <module>`` in a separate process (blocking, sync)."""
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            module,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
            "--no-access-log",
        ],
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    spawned = _Process(name=name, process=process)

    def _drain() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            spawned.output.append(line)

    threading.Thread(target=_drain, daemon=True, name=f"drain-{name}").start()
    return spawned


def _stop_process(spawned: _Process) -> None:
    process = spawned.process
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)


async def _wait_http_ok(
    client: httpx.AsyncClient,
    url: str,
    *,
    spawned: _Process,
    wait_s: float,
) -> None:
    """Poll ``url`` until it answers ``200``; fail with the process log."""
    deadline = time.monotonic() + wait_s
    last: str = "no response"
    while time.monotonic() < deadline:
        if spawned.process.poll() is not None:
            raise AssertionError(
                f"{spawned.name} exited with code {spawned.process.returncode}:\n"
                f"{spawned.dump()}"
            )
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            last = repr(exc)
        else:
            if response.status_code == 200:
                return
            last = f"{response.status_code} {response.text[:300]}"
        await asyncio.sleep(0.25)
    raise AssertionError(
        f"{spawned.name} {url} was not green after {wait_s}s "
        f"(last: {last}):\n{spawned.dump()}"
    )


async def _wait_customer_consumer(
    spawned: _Process,
    *,
    wait_s: float,
    marker: str = "Setting newly assigned partitions",
) -> None:
    """Wait until the customer BFF's realtime consumer owns its partitions.

    The BFF uses ``auto_offset_reset="latest"``, so an event published before
    the group assignment completes would be silently skipped. The aiokafka
    consumer logs the assignment itself; waiting for that log line is more
    reliable than ``list_consumer_groups`` (which misses brand-new groups in
    aiokafka 0.14) and does not depend on the process id.
    """
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if spawned.process.poll() is not None:
            raise AssertionError(
                f"{spawned.name} exited with code {spawned.process.returncode} "
                f"before its consumer joined:\n{spawned.dump()}"
            )
        if marker in spawned.dump():
            return
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"{spawned.name} consumer did not report {marker!r} within "
        f"{wait_s}s:\n{spawned.dump()}"
    )


# ---------------------------------------------------------------------------
# Kafka / alembic helpers
# ---------------------------------------------------------------------------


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


def _alembic_config() -> AlembicConfig:
    cfg = AlembicConfig(str(_CORE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_CORE_DIR / "alembic"))
    cfg.set_main_option("prepend_sys_path", str(_CORE_DIR / "src"))
    return cfg


def _run_alembic_upgrade() -> None:
    alembic_command.upgrade(_alembic_config(), "head")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# ---------------------------------------------------------------------------
# HTTP polling helpers
# ---------------------------------------------------------------------------


async def _wait_customer_order(
    client: httpx.AsyncClient,
    base_url: str,
    order_id: UUID,
    *,
    statuses: set[str],
    wait_s: float = _HTTP_WAIT_TIMEOUT_S,
    description: str,
) -> dict[str, Any]:
    deadline = time.monotonic() + wait_s
    last = "no response"
    while time.monotonic() < deadline:
        response = await client.get(
            f"{base_url}/customer/orders/{order_id}",
            headers=_customer_headers(),
        )
        if response.status_code == 200:
            body = response.json()
            if body.get("status") in statuses:
                return body
            last = f"status={body.get('status')!r}"
        else:
            last = f"{response.status_code} {response.text[:300]}"
        await asyncio.sleep(_POLL_INTERVAL_S)
    raise AssertionError(
        f"{description}: order {order_id} did not reach {statuses} within "
        f"{wait_s}s (last: {last})"
    )


async def _wait_seller_order(
    client: httpx.AsyncClient,
    base_url: str,
    order_id: UUID,
    *,
    wait_s: float = _HTTP_WAIT_TIMEOUT_S,
) -> dict[str, Any]:
    deadline = time.monotonic() + wait_s
    last = "no response"
    while time.monotonic() < deadline:
        response = await client.get(
            f"{base_url}/seller/orders",
            params={"pageSize": 100},
            headers=_seller_headers(),
        )
        if response.status_code == 200:
            body = response.json()
            for item in body.get("items", []):
                if item.get("orderId") == str(order_id):
                    return item
            last = f"total={body.get('total')!r}"
        else:
            last = f"{response.status_code} {response.text[:300]}"
        await asyncio.sleep(_POLL_INTERVAL_S)
    raise AssertionError(
        f"seller did not see order {order_id} within {wait_s}s (last: {last})"
    )


async def _wait_courier_delivery(
    client: httpx.AsyncClient,
    base_url: str,
    order_id: UUID,
    *,
    statuses: set[str],
    wait_s: float = _HTTP_WAIT_TIMEOUT_S,
) -> dict[str, Any]:
    deadline = time.monotonic() + wait_s
    last = "no response"
    while time.monotonic() < deadline:
        response = await client.get(
            f"{base_url}/courier/deliveries",
            params={"pageSize": 100},
            headers=_courier_headers(),
        )
        if response.status_code == 200:
            body = response.json()
            for item in body.get("items", []):
                if (
                    item.get("orderId") == str(order_id)
                    and item.get("status") in statuses
                ):
                    return item
            last = f"total={body.get('total')!r}"
        else:
            last = f"{response.status_code} {response.text[:300]}"
        await asyncio.sleep(_POLL_INTERVAL_S)
    raise AssertionError(
        f"courier did not get delivery for order {order_id} in {statuses} "
        f"within {wait_s}s (last: {last})"
    )


# ---------------------------------------------------------------------------
# SSE helpers
# ---------------------------------------------------------------------------


class _SSETimeoutError(Exception):
    """No frame arrived before the deadline."""


@dataclass(frozen=True)
class _SSEFrame:
    event: str | None
    data: dict[str, Any]
    event_id: str | None
    raw_data: str


class _SSEStream:
    """Read a single ``text/event-stream`` response into a bounded queue."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        url: str,
        *,
        headers: dict[str, str],
        queue_size: int = 128,
    ) -> None:
        self._client = client
        self._url = url
        self._headers = {**headers, "Accept": "text/event-stream"}
        self._queue: asyncio.Queue[_SSEFrame | None] = asyncio.Queue(maxsize=queue_size)
        self._task: asyncio.Task[None] | None = None
        self._error: BaseException | None = None
        self.frames: list[_SSEFrame] = []

    async def __aenter__(self) -> _SSEStream:
        self._task = asyncio.create_task(self._read(), name="sse-reader")
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        assert self._task is not None
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def _read(self) -> None:
        try:
            async with self._client.stream(
                "GET", self._url, headers=self._headers
            ) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise AssertionError(
                        f"SSE {self._url} answered {response.status_code}: "
                        f"{body.decode('utf-8', errors='replace')[:500]}"
                    )
                event: str | None = None
                event_id: str | None = None
                data_lines: list[str] = []

                def flush() -> None:
                    nonlocal event, event_id, data_lines
                    if event is None and not data_lines:
                        return
                    payload = "\n".join(data_lines)
                    frame = _SSEFrame(
                        event=event,
                        data=json.loads(payload) if payload else {},
                        event_id=event_id,
                        raw_data=payload,
                    )
                    self.frames.append(frame)
                    self._queue.put_nowait(frame)
                    event = None
                    event_id = None
                    data_lines = []

                async for line in response.aiter_lines():
                    if line == "":
                        flush()
                        continue
                    if line.startswith(":"):
                        continue  # heartbeat comment
                    if line.startswith("event:"):
                        event = line[len("event:") :].strip()
                    elif line.startswith("id:"):
                        event_id = line[len("id:") :].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[len("data:") :].lstrip(" "))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # surfaced through ``next_frame``
            self._error = exc
            with contextlib.suppress(asyncio.QueueFull):
                self._queue.put_nowait(None)

    async def next_frame(
        self,
        *,
        wait_s: float,
        predicate: Callable[[_SSEFrame], bool] | None = None,
    ) -> _SSEFrame:
        deadline = time.monotonic() + wait_s
        while True:
            if self._error is not None:
                raise AssertionError(f"SSE stream failed: {self._error!r}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _SSETimeoutError
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=remaining)
            except TimeoutError as exc:
                raise _SSETimeoutError from exc
            if item is None:
                raise AssertionError(f"SSE stream closed unexpectedly: {self._error!r}")
            if predicate is None or predicate(item):
                return item

    async def expect_no_frame(self, *, window_s: float, description: str) -> None:
        try:
            frame = await self.next_frame(wait_s=window_s)
        except _SSETimeoutError:
            return
        raise AssertionError(f"{description}: unexpected frame {frame!r}")


def _assert_status_frame(
    frame: _SSEFrame,
    *,
    order_id: UUID,
    status: str,
    version: int,
    from_status: object = _ABSENT,
) -> None:
    assert frame.event == "status", frame
    data = frame.data
    expected_keys = {"orderId", "status", "changedAt", "version"}
    if from_status is not _ABSENT:
        expected_keys.add("fromStatus")
    assert set(data) == expected_keys, data
    assert data["orderId"] == str(order_id)
    assert data["status"] == status
    assert data["version"] == version
    assert frame.event_id == str(version)
    changed_at = datetime.fromisoformat(data["changedAt"].replace("Z", "+00:00"))
    assert changed_at.tzinfo is not None
    if from_status is _ABSENT:
        assert "fromStatus" not in data
    else:
        assert data["fromStatus"] == from_status


def _assert_versions_increase(frames: list[_SSEFrame]) -> None:
    versions = [frame.data["version"] for frame in frames]
    assert versions == sorted(versions), versions
    assert len(set(versions)) == len(versions), versions


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def postgres_url(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    with PostgresContainer("postgres:16-alpine") as pg:
        url = pg.get_connection_url().replace(
            "postgresql+psycopg2", "postgresql+asyncpg"
        )
        # ``alembic/env.py`` calls ``asyncio.run(...)`` internally, which fails
        # inside an already-running loop; migrate from a worker thread.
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
async def seeded(postgres_url: str) -> AsyncIterator[None]:
    """Insert demo users/products exactly like the demo stack does."""
    report = await seed_from_url(postgres_url)
    assert report.created_users or report.created_products
    yield


@pytest_asyncio.fixture
async def db(postgres_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(postgres_url, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@dataclass(frozen=True)
class _Stack:
    core_url: str
    customer_url: str
    seller_url: str
    courier_url: str


@pytest_asyncio.fixture
async def stack(
    postgres_url: str,
    kafka_bootstrap: str,
    topics: None,
    seeded: None,
) -> AsyncIterator[_Stack]:
    processes: list[_Process] = []

    core_env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("DATABASE_URL", "KAFKA_"))
    }
    pythonpath = str(_CORE_DIR / "src")
    if core_env.get("PYTHONPATH"):
        pythonpath = f"{pythonpath}{os.pathsep}{core_env['PYTHONPATH']}"
    core_env.update(
        {
            "DATABASE_URL": postgres_url,
            "KAFKA_BOOTSTRAP_SERVERS": kafka_bootstrap,
            "KAFKA_GROUP_ID": f"e2e-mvp-{uuid4()}",
            "OUTBOX_POLL_INTERVAL_MS": "100",
            "DELIVERY_ASSIGNMENT_INTERVAL_S": "1",
            "LOG_LEVEL": "INFO",
            "PYTHONPATH": pythonpath,
        }
    )

    core_port = _free_port()
    core = _spawn_uvicorn(
        name="core",
        module="main:app",
        port=core_port,
        cwd=_CORE_DIR,
        env=core_env,
    )
    processes.append(core)
    core_url = f"http://127.0.0.1:{core_port}"

    async with httpx.AsyncClient(timeout=5.0) as readiness:
        try:
            await _wait_http_ok(
                readiness,
                f"{core_url}/ready",
                spawned=core,
                wait_s=_CORE_READY_TIMEOUT_S,
            )
            # Consumers and the outbox relay start inside the lifespan; give
            # their group joins a moment before publishing anything.
            await asyncio.sleep(_STARTUP_GRACE_S)

            bff_specs = (
                ("customer", "customer_bff.main:app", _CUSTOMER_MANIFEST),
                ("seller", "seller_bff.main:app", _SELLER_MANIFEST),
                ("courier", "courier_bff.main:app", _COURIER_MANIFEST),
            )
            base_env = {
                key: value
                for key, value in os.environ.items()
                if not key.upper().startswith("BFF_")
            }
            base_env.update(
                {
                    "BFF_CORE_API_URL": core_url,
                    "BFF_KAFKA_BOOTSTRAP_SERVERS": kafka_bootstrap,
                    "BFF_LOG_LEVEL": "INFO",
                    "BFF_CORE_API_TIMEOUT_S": "10",
                    "BFF_CORE_API_RETRIES": "2",
                }
            )

            bffs: dict[str, _Process] = {}
            for service, module, manifest in bff_specs:
                env = {
                    **base_env,
                    "BFF_MANIFEST_PATH": str(manifest),
                    "BFF_SERVICE_NAME": service,
                }
                port = _free_port()
                spawned = _spawn_uvicorn(
                    name=f"{service}-bff",
                    module=module,
                    port=port,
                    cwd=_REPO_ROOT,
                    env=env,
                )
                spawned.base_url = f"http://127.0.0.1:{port}"
                processes.append(spawned)
                bffs[service] = spawned

            await asyncio.gather(
                *(
                    _wait_http_ok(
                        readiness,
                        f"{spawned.base_url}/health",
                        spawned=spawned,
                        wait_s=_BFF_READY_TIMEOUT_S,
                    )
                    for spawned in bffs.values()
                )
            )
            await asyncio.gather(
                *(
                    _wait_http_ok(
                        readiness,
                        f"{spawned.base_url}/ready",
                        spawned=spawned,
                        wait_s=_BFF_READY_TIMEOUT_S,
                    )
                    for spawned in bffs.values()
                )
            )

            customer = bffs["customer"]
            await _wait_customer_consumer(
                customer,
                wait_s=_BFF_READY_TIMEOUT_S,
            )

            yield _Stack(
                core_url=core_url,
                customer_url=bffs["customer"].base_url,
                seller_url=bffs["seller"].base_url,
                courier_url=bffs["courier"].base_url,
            )
        finally:
            for spawned in reversed(processes):
                _stop_process(spawned)


# ---------------------------------------------------------------------------
# the test
# ---------------------------------------------------------------------------


async def test_mvp_flow_via_bff(
    stack: _Stack,
    db: async_sessionmaker[AsyncSession],
) -> None:
    timeout = httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=10.0) as client:
        # ---- 1: the seeded catalog is visible to the customer ---------------
        catalog = await client.get(
            f"{stack.customer_url}/customer/catalog",
            params={"q": "Widget"},
            headers=_customer_headers(),
        )
        assert catalog.status_code == 200, catalog.text
        items = catalog.json()["items"]
        product = next(
            (
                item
                for item in items
                if item["productId"] == str(PRODUCT_IDS[0])
            ),
            None,
        )
        assert product is not None, items
        assert product["sellerId"] == str(SELLER_ID)
        assert product["price"] == _UNIT_PRICE
        assert product["availableQuantity"] >= _QUANTITY

        # ---- 2: checkout through the customer BFF --------------------------
        checkout = await client.post(
            f"{stack.customer_url}/customer/orders",
            headers={**_customer_headers(), "Idempotency-Key": _CHECKOUT_KEY},
            json={
                "items": [
                    {"productId": str(PRODUCT_IDS[0]), "quantity": _QUANTITY}
                ],
                "deliveryAddress": dict(DELIVERY_ADDRESS),
                "recipient": dict(RECIPIENT),
            },
        )
        assert checkout.status_code == 202, checkout.text
        accepted = checkout.json()
        order_id = UUID(accepted["orderId"])
        assert accepted["status"] == "new"
        assert accepted["statusUrl"] == f"/customer/orders/{order_id}"

        order_new = await _wait_customer_order(
            client,
            stack.customer_url,
            order_id,
            statuses={"new"},
            description="checkout",
        )
        assert order_new["customerId"] == str(CUSTOMER_ID)
        assert order_new["version"] == 1
        assert order_new["status"] == "new"
        assert order_new["totalAmount"] == {
            "amount": "200.00",
            "currency": "RUB",
        }
        assert order_new["shippedAt"] is None
        assert order_new["deliveredAt"] is None
        (item,) = order_new["items"]
        assert item["productId"] == str(PRODUCT_IDS[0])
        assert item["sellerId"] == str(SELLER_ID)
        assert item["quantity"] == _QUANTITY
        assert item["shipped"] is False

        # ---- 3: SSE snapshot + seller ships --------------------------------
        async with httpx.AsyncClient(timeout=timeout) as stream_client:
            async with _SSEStream(
                stream_client,
                f"{stack.customer_url}/customer/orders/{order_id}/stream",
                headers=_customer_headers(),
            ) as live:
                snapshot = await live.next_frame(wait_s=_SSE_OPEN_TIMEOUT_S)
                _assert_status_frame(
                    snapshot,
                    order_id=order_id,
                    status="new",
                    version=1,
                )
                assert "fromStatus" not in snapshot.data

                seller_order = await _wait_seller_order(
                    client, stack.seller_url, order_id
                )
                assert seller_order["status"] == "new"
                assert {item["productId"] for item in seller_order["items"]} == {
                    str(PRODUCT_IDS[0])
                }

                ship = await client.post(
                    f"{stack.seller_url}/seller/orders/{order_id}/ship",
                    headers={**_seller_headers(), "Idempotency-Key": _SHIP_KEY},
                )
                assert ship.status_code == 202, ship.text
                assert ship.json()["orderId"] == str(order_id)

                order_shipped = await _wait_customer_order(
                    client,
                    stack.customer_url,
                    order_id,
                    statuses={"shipped"},
                    description="seller ship",
                )
                assert order_shipped["version"] == 2
                assert order_shipped["shippedAt"] is not None
                assert order_shipped["deliveredAt"] is None

                shipped_frame = await live.next_frame(
                    wait_s=_SSE_EVENT_TIMEOUT_S,
                    predicate=lambda frame: frame.data.get("status") == "shipped",
                )
                _assert_status_frame(
                    shipped_frame,
                    order_id=order_id,
                    status="shipped",
                    version=2,
                    from_status="new",
                )
                _assert_versions_increase(live.frames)
                assert [frame.data["version"] for frame in live.frames] == [1, 2]

            # ---- 4: reconnect with Last-Event-ID catches up -----------------
            # ``Last-Event-ID: 1`` is the previous snapshot version, so the
            # reconnected stream must send the newer snapshot (version 2) and
            # then keep delivering live frames.
            async with _SSEStream(
                stream_client,
                f"{stack.customer_url}/customer/orders/{order_id}/stream",
                headers={**_customer_headers(), "Last-Event-ID": "1"},
            ) as live_after_reconnect:
                catch_up = await live_after_reconnect.next_frame(
                    wait_s=_SSE_OPEN_TIMEOUT_S
                )
                _assert_status_frame(
                    catch_up,
                    order_id=order_id,
                    status="shipped",
                    version=2,
                )

                # ---- 5: courier auto-assignment + delivery -----------------
                delivery = await _wait_courier_delivery(
                    client,
                    stack.courier_url,
                    order_id,
                    statuses={"assigned"},
                )
                delivery_id = UUID(delivery["deliveryId"])
                assert delivery["courierId"] == str(COURIER_ID)
                assert delivery["status"] == "assigned"
                assert delivery["orderSummary"]["itemsCount"] == 1
                assert delivery["orderSummary"]["items"][0][
                    "productId"
                ] == str(PRODUCT_IDS[0])
                assert delivery["deliveredAt"] is None

                # A courier who does not own the delivery is rejected before
                # any command is published.
                foreign = await client.post(
                    f"{stack.courier_url}/courier/deliveries/"
                    f"{delivery_id}/delivered",
                    headers={
                        **_courier_headers(_FOREIGN_COURIER_ID),
                        "Idempotency-Key": _FOREIGN_DELIVERY_KEY,
                    },
                )
                assert foreign.status_code == 403, foreign.text
                assert foreign.headers["content-type"].startswith(
                    "application/problem+json"
                )

                delivered = await client.post(
                    f"{stack.courier_url}/courier/deliveries/"
                    f"{delivery_id}/delivered",
                    headers={
                        **_courier_headers(),
                        "Idempotency-Key": _DELIVERY_KEY,
                    },
                )
                assert delivered.status_code == 202, delivered.text
                assert delivered.json()["deliveryId"] == str(delivery_id)

                order_delivered = await _wait_customer_order(
                    client,
                    stack.customer_url,
                    order_id,
                    statuses={"delivered"},
                    description="courier delivered",
                )
                assert order_delivered["version"] == 3
                assert order_delivered["shippedAt"] is not None
                assert order_delivered["deliveredAt"] is not None

                delivered_frame = await live_after_reconnect.next_frame(
                    wait_s=_SSE_EVENT_TIMEOUT_S,
                    predicate=lambda frame: frame.data.get("status") == "delivered",
                )
                _assert_status_frame(
                    delivered_frame,
                    order_id=order_id,
                    status="delivered",
                    version=3,
                    from_status="shipped",
                )
                _assert_versions_increase(live_after_reconnect.frames)
                assert [
                    frame.data["version"]
                    for frame in live_after_reconnect.frames
                ] == [2, 3]

            # ---- 6: Last-Event-ID == current version -> no duplicate --------
            async with _SSEStream(
                stream_client,
                f"{stack.customer_url}/customer/orders/{order_id}/stream",
                headers={**_customer_headers(), "Last-Event-ID": "3"},
            ) as tail:
                await tail.expect_no_frame(
                    window_s=_SSE_QUIET_WINDOW_S,
                    description=(
                        "Last-Event-ID=3 must not re-send the version-3 snapshot"
                    ),
                )
                assert tail.frames == []

        # ---- 7: foreign customer cannot read the order ---------------------
        foreign_read = await client.get(
            f"{stack.customer_url}/customer/orders/{order_id}",
            headers=_customer_headers(_FOREIGN_CUSTOMER_ID),
        )
        assert foreign_read.status_code in {403, 404}, foreign_read.text
        assert foreign_read.headers["content-type"].startswith(
            "application/problem+json"
        )

    # ---- 8: persisted state matches the API view ---------------------------
    async with db() as session:
        order_row = (
            await session.execute(
                select(OrderModel).where(OrderModel.id == order_id)
            )
        ).scalar_one()
        delivery_row = (
            await session.execute(
                select(DeliveryModel).where(DeliveryModel.order_id == order_id)
            )
        ).scalar_one()

    assert order_row.status == "delivered"
    assert order_row.version == 3
    assert order_row.shipped_at is not None
    assert order_row.delivered_at is not None
    assert delivery_row.status == "delivered"
    assert delivery_row.courier_id == COURIER_ID
    assert delivery_row.assignment_mode == "auto"
    assert delivery_row.version == 3
    assert delivery_row.delivered_at is not None
