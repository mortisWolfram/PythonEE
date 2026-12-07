"""Alembic migration coverage for the checkout schema (T4).

Covers, on a dedicated empty schema inside the shared Postgres testcontainer:

1. ``alembic upgrade head`` creates every checkout column;
2. ``downgrade 0003`` / ``downgrade 0002`` + ``upgrade head`` round-trips
   cleanly (including dropping/restoring the ``0004`` ``version`` column);
3. the ``0003`` backfill of legacy ``orders`` / ``order_items`` rows written
   against the pre-checkout (``0002``) schema: sentinel ``delivery_address`` /
   ``recipient`` that validate against ``common.schema.json``,
   ``order_items.name = 'unknown'``, ``total_amount = SUM(...)``,
   ``total_currency = 'RUB'``;
4. the ``0004`` backfill of ``orders.version``: ``1`` for ``created``,
   ``2`` for ``shipped``;
5. the ``0005`` delivery schema (``deliveries``, ``order_delivery_snapshots``,
   ``orders.delivered_at``) and its backfill: a delivery per ``shipped`` order
   with items, none for other statuses.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import jsonschema
import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from referencing import Registry, Resource
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration

_CORE_DIR = Path(__file__).resolve().parents[2]  # .../core
_EVENTS_DIR = _CORE_DIR.parent / "doc" / "contracts" / "events"
_COMMON_URI = "https://python-ee.local/contracts/events/common.schema.json"

_SENTINEL_ADDRESS = {
    "country": "XX",
    "city": "unknown",
    "street": "unknown",
    "building": "unknown",
    "postalCode": "000000",
}
_SENTINEL_RECIPIENT = {"name": "unknown", "phone": "+70000000000"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _alembic_config() -> AlembicConfig:
    # Same approach as ``tests/e2e/test_order_flow.py``: resolve the relative
    # paths of ``alembic.ini`` against the test file so the suite runs from
    # any working directory.
    cfg = AlembicConfig(str(_CORE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(_CORE_DIR / "alembic"))
    cfg.set_main_option("prepend_sys_path", str(_CORE_DIR / "src"))
    return cfg


async def _run_alembic(operation: str, revision: str) -> None:
    def apply() -> None:
        cfg = _alembic_config()
        if operation == "upgrade":
            alembic_command.upgrade(cfg, revision)
        else:
            alembic_command.downgrade(cfg, revision)

    # ``alembic/env.py`` calls ``asyncio.run(...)``, which fails inside the
    # running pytest-asyncio loop -> run the migration in a worker thread.
    await asyncio.to_thread(apply)


async def _columns(engine: AsyncEngine, table: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = :table"
            ),
            {"table": table},
        )
    return {row[0] for row in rows}


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            )
        )
    return {row[0] for row in rows}


async def _revision(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        version = await conn.execute(text("SELECT version_num FROM alembic_version"))
        return str(version.scalar_one())


def _schema_validator(def_name: str) -> jsonschema.Draft202012Validator:
    common = json.loads((_EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8"))
    registry = Registry().with_resource(_COMMON_URI, Resource.from_contents(common))
    return jsonschema.Draft202012Validator(
        {"$ref": f"{_COMMON_URI}#/$defs/{def_name}"}, registry=registry
    )


async def _insert_legacy_order(
    engine: AsyncEngine,
    *,
    order_id: UUID,
    customer_id: UUID,
    items: list[tuple[UUID, int, str]],
) -> None:
    """Insert a row in the pre-checkout (0002) schema: no address, no totals."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO orders (id, customer_id, tenant_id, status, created_at) "
                "VALUES (:id, :customer, 'tenant-1', 'created', now())"
            ).bindparams(
                bindparam("id", type_=sa.Uuid),
                bindparam("customer", type_=sa.Uuid),
            ),
            {"id": order_id, "customer": customer_id},
        )
        for product_id, quantity, unit_price in items:
            await conn.execute(
                text(
                    "INSERT INTO order_items "
                    "(id, order_id, product_id, seller_id, quantity, "
                    " unit_price_amount, unit_price_currency, shipped) "
                    "VALUES (:id, :order, :product, :seller, :quantity, "
                    ":price, 'RUB', false)"
                ).bindparams(
                    bindparam("id", type_=sa.Uuid),
                    bindparam("order", type_=sa.Uuid),
                    bindparam("product", type_=sa.Uuid),
                    bindparam("seller", type_=sa.Uuid),
                ),
                {
                    "id": uuid4(),
                    "order": order_id,
                    "product": product_id,
                    "seller": uuid4(),
                    "quantity": quantity,
                    "price": Decimal(unit_price),
                },
            )


async def _insert_order_0004(
    engine: AsyncEngine,
    *,
    order_id: UUID,
    customer_id: UUID,
    status: str,
    items: list[tuple[UUID, str, int, str]],
) -> None:
    """Insert a fully-populated order into the post-0003/0004 schema.

    ``items`` is ``(product_id, name, quantity, unit_price)``. Used to feed the
    ``0005`` delivery backfill, which needs valid addresses/totals.
    """
    total = sum(Decimal(price) * quantity for _, _, quantity, price in items)
    shipped = status == "shipped"
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO orders ("
                " id, customer_id, tenant_id, status, created_at, shipped_at, "
                " delivery_address, recipient, comment, total_amount, "
                " total_currency, version"
                ") VALUES ("
                " :id, :customer, 'tenant-1', :status, now(), :shipped_at, "
                " CAST(:address AS jsonb), CAST(:recipient AS jsonb), NULL, "
                " :total, 'RUB', "
                " :version"
                ")"
            ).bindparams(
                bindparam("id", type_=sa.Uuid),
                bindparam("customer", type_=sa.Uuid),
            ),
            {
                "id": order_id,
                "customer": customer_id,
                "status": status,
                "shipped_at": datetime.now(UTC) if shipped else None,
                "address": json.dumps(_SENTINEL_ADDRESS),
                "recipient": json.dumps(_SENTINEL_RECIPIENT),
                "total": total,
                "version": 2 if shipped else 1,
            },
        )
        for product_id, name, quantity, unit_price in items:
            await conn.execute(
                text(
                    "INSERT INTO order_items "
                    "(id, order_id, product_id, seller_id, name, quantity, "
                    " unit_price_amount, unit_price_currency, shipped) "
                    "VALUES (:id, :order, :product, :seller, :name, :quantity, "
                    ":price, 'RUB', :shipped)"
                ).bindparams(
                    bindparam("id", type_=sa.Uuid),
                    bindparam("order", type_=sa.Uuid),
                    bindparam("product", type_=sa.Uuid),
                    bindparam("seller", type_=sa.Uuid),
                ),
                {
                    "id": uuid4(),
                    "order": order_id,
                    "product": product_id,
                    "seller": uuid4(),
                    "name": name,
                    "quantity": quantity,
                    "price": Decimal(unit_price),
                    "shipped": status == "shipped",
                },
            )


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def migration_engine(
    postgres_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncEngine]:
    monkeypatch.setenv("DATABASE_URL", postgres_url)
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "unused-for-migrations")

    engine = create_async_engine(postgres_url, poolclass=NullPool)
    # Start from a completely empty schema. ``DROP SCHEMA ... CASCADE`` also
    # removes ``alembic_version``, so every test migrates from scratch and the
    # shared session container is restored by the other fixtures afterwards.
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    try:
        yield engine
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


async def test_upgrade_head_creates_checkout_columns(
    migration_engine: AsyncEngine,
) -> None:
    await _run_alembic("upgrade", "head")

    order_columns = await _columns(migration_engine, "orders")
    item_columns = await _columns(migration_engine, "order_items")
    tables = await _tables(migration_engine)

    assert {
        "delivery_address",
        "recipient",
        "comment",
        "total_amount",
        "total_currency",
        "version",
        "delivered_at",
    } <= order_columns
    assert "name" in item_columns
    assert {"order_delivery_snapshots", "deliveries"} <= tables
    assert await _revision(migration_engine) == "0005"


async def test_downgrade_to_0002_and_upgrade_back(
    migration_engine: AsyncEngine,
) -> None:
    await _run_alembic("upgrade", "head")

    # 0004 adds ``orders.version``; downgrading to 0003 must drop it again.
    await _run_alembic("downgrade", "0003")

    assert await _revision(migration_engine) == "0003"
    assert "version" not in await _columns(migration_engine, "orders")

    await _run_alembic("downgrade", "0002")

    assert await _revision(migration_engine) == "0002"
    order_columns = await _columns(migration_engine, "orders")
    assert "delivery_address" not in order_columns
    assert "total_amount" not in order_columns
    assert "name" not in await _columns(migration_engine, "order_items")

    await _run_alembic("upgrade", "head")

    assert await _revision(migration_engine) == "0005"
    order_columns = await _columns(migration_engine, "orders")
    assert {"delivery_address", "recipient", "total_amount"} <= order_columns
    assert "name" in await _columns(migration_engine, "order_items")
    # ``version`` is re-created by migration 0004, ``delivered_at`` by 0005.
    assert "version" in order_columns
    assert "delivered_at" in order_columns


async def test_0005_downgrade_drops_delivery_schema(
    migration_engine: AsyncEngine,
) -> None:
    await _run_alembic("upgrade", "head")

    await _run_alembic("downgrade", "0004")

    assert await _revision(migration_engine) == "0004"
    assert "delivered_at" not in await _columns(migration_engine, "orders")
    tables = await _tables(migration_engine)
    assert "deliveries" not in tables
    assert "order_delivery_snapshots" not in tables

    await _run_alembic("upgrade", "head")

    assert await _revision(migration_engine) == "0005"
    assert "delivered_at" in await _columns(migration_engine, "orders")
    tables = await _tables(migration_engine)
    assert {"deliveries", "order_delivery_snapshots"} <= tables


async def test_0005_backfills_delivery_for_shipped_orders(
    migration_engine: AsyncEngine,
) -> None:
    await _run_alembic("upgrade", "0004")

    customer = uuid4()
    shipped_order = uuid4()
    created_order = uuid4()
    empty_shipped_order = uuid4()
    product_a, product_b = uuid4(), uuid4()

    await _insert_order_0004(
        migration_engine,
        order_id=shipped_order,
        customer_id=customer,
        status="shipped",
        items=[
            (product_a, "Widget", 2, "100.00"),
            (product_b, "Gadget", 1, "50.00"),
        ],
    )
    await _insert_order_0004(
        migration_engine,
        order_id=created_order,
        customer_id=customer,
        status="created",
        items=[(product_a, "Widget", 1, "100.00")],
    )
    # Shipped but with no items: the EXISTS guard must skip it.
    await _insert_order_0004(
        migration_engine,
        order_id=empty_shipped_order,
        customer_id=customer,
        status="shipped",
        items=[],
    )

    await _run_alembic("upgrade", "head")

    async with migration_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT order_id, tenant_id, courier_id, status, address, "
                    "recipient, items, assignment_mode, assigned_by, version "
                    "FROM deliveries"
                )
            )
        ).all()

    by_order = {row.order_id: row for row in rows}
    assert set(by_order) == {shipped_order}

    delivery = by_order[shipped_order]
    assert delivery.tenant_id == "tenant-1"
    assert delivery.courier_id is None
    assert delivery.status == "pending_assignment"
    assert delivery.address == _SENTINEL_ADDRESS
    assert delivery.recipient == _SENTINEL_RECIPIENT
    assert delivery.assignment_mode is None
    assert delivery.assigned_by is None
    assert delivery.version == 1
    # ``jsonb_agg`` orders by the random ``order_items.id``, so compare
    # order-insensitively.
    assert sorted(delivery.items, key=lambda item: item["productId"]) == sorted(
        [
            {"productId": str(product_a), "name": "Widget", "quantity": 2},
            {"productId": str(product_b), "name": "Gadget", "quantity": 1},
        ],
        key=lambda item: item["productId"],
    )

    assert created_order not in by_order
    assert empty_shipped_order not in by_order


async def test_0004_backfills_version(migration_engine: AsyncEngine) -> None:
    """0004 backfills ``orders.version``: 1 for ``created``, 2 for ``shipped``."""
    # Start from the pre-checkout schema so ``_insert_legacy_order`` can omit
    # the NOT NULL address/totals columns; 0003 backfills them on the way up.
    await _run_alembic("upgrade", "0002")

    # ``version`` does not exist yet before migration 0004.
    assert "version" not in await _columns(migration_engine, "orders")

    created_order = uuid4()
    shipped_order = uuid4()
    customer = uuid4()
    product = uuid4()

    # ``_insert_legacy_order`` hardcodes status 'created' (0002 default).
    await _insert_legacy_order(
        migration_engine,
        order_id=created_order,
        customer_id=customer,
        items=[(product, 1, "100.00")],
    )
    await _insert_legacy_order(
        migration_engine,
        order_id=shipped_order,
        customer_id=customer,
        items=[(product, 1, "100.00")],
    )
    # Model an already-shipped order: 0004 is the one bumping its version.
    async with migration_engine.begin() as conn:
        await conn.execute(
            text("UPDATE orders SET status = 'shipped' WHERE id = :id").bindparams(
                bindparam("id", type_=sa.Uuid)
            ),
            {"id": shipped_order},
        )

    await _run_alembic("upgrade", "head")

    assert await _revision(migration_engine) == "0005"

    async with migration_engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT id, status, version FROM orders"))
        ).all()

    versions = {row.id: row.version for row in rows}
    assert versions[created_order] == 1
    assert versions[shipped_order] == 2


async def test_0003_backfills_legacy_rows(migration_engine: AsyncEngine) -> None:
    await _run_alembic("upgrade", "0002")

    populated_order = uuid4()
    empty_order = uuid4()
    customer = uuid4()
    product_a, product_b = uuid4(), uuid4()
    await _insert_legacy_order(
        migration_engine,
        order_id=populated_order,
        customer_id=customer,
        items=[
            (product_a, 2, "100.00"),
            (product_b, 3, "50.00"),
        ],
    )
    # An order without items must get ``0`` instead of NULL.
    await _insert_legacy_order(
        migration_engine,
        order_id=empty_order,
        customer_id=customer,
        items=[],
    )

    await _run_alembic("upgrade", "head")

    async with migration_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, delivery_address, recipient, total_amount, "
                    "total_currency FROM orders ORDER BY created_at"
                )
            )
        ).all()

    by_id = {row.id: row for row in rows}

    for order_id in (populated_order, empty_order):
        row = by_id[order_id]
        assert row.delivery_address == _SENTINEL_ADDRESS
        assert row.recipient == _SENTINEL_RECIPIENT
        # The sentinels must satisfy the checked-in event contract.
        _schema_validator("Address").validate(row.delivery_address)
        _schema_validator("Recipient").validate(row.recipient)
        assert row.total_currency == "RUB"

    # SUM(unit_price_amount * quantity) = 2*100.00 + 3*50.00 = 350.00
    assert by_id[populated_order].total_amount == Decimal("350.00")
    assert by_id[empty_order].total_amount == Decimal("0.00")

    async with migration_engine.connect() as conn:
        item_names = (
            await conn.execute(
                text("SELECT name FROM order_items WHERE order_id = :id").bindparams(
                    bindparam("id", type_=sa.Uuid)
                ),
                {"id": populated_order},
            )
        ).scalars().all()

    assert list(item_names) == ["unknown", "unknown"]

    # ``comment`` did not exist before 0003 and stays NULL for legacy rows.
    async with migration_engine.connect() as conn:
        comment = await conn.execute(
            text("SELECT comment FROM orders WHERE id = :id").bindparams(
                bindparam("id", type_=sa.Uuid)
            ),
            {"id": populated_order},
        )
        assert comment.scalar_one() is None
