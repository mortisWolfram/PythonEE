# PythonEE Core

Event-driven модульный монолит: `identity` / `catalog` / `orders` /
`delivery` / `notifications`. Изменяющая состояние интеграция — через
Apache Kafka; HTTP — `/health`, `/ready` и внутренний read-only API
(Phase 2+). Полная архитектура — [`../doc/architecture.md`](../doc/architecture.md),
контракт MVP — [`../doc/mvp-scope.md`](../doc/mvp-scope.md).

**Статус:** каркас ядра завершён; сквозной сценарий create/ship работает
end-to-end. Клиенты (`clients/`, `packages/bff-kit`) и delivery — Phase 1–6.

## Что уже работает

| Модуль | Kafka-команды (in) | События (out) |
|---|---|---|
| `catalog` | `catalog.commands.create-product.v1` | — (write-only) |
| `orders` | `orders.commands.create.v1`, `orders.commands.ship.v1` | `orders.events.order-placed.v1`, `orders.events.order-shipped.v1`, `orders.events.order-status-changed.v1` |
| `notifications` | подписан на `orders.events.order-placed.v1`, `orders.events.order-shipped.v1` | — (только логирует) |
| `identity` | — | — (справочник) |

**Надёжность:** Transactional Outbox + идемпотентный consumer (dedup по `messageId`
через `processed_messages`) + best-effort DLQ (лог + commit).

---

## HTTP read-only API

Внутренний read-only API для BFF (контракт — `doc/contracts/`, идентичность
приходит заголовками `X-User-Id` / `X-User-Role` / `X-Tenant-Id`):

- `GET /api/v1/orders` — список заказов, scope по роли (`customer` — свои
  заказы, `seller` — заказы со своими позициями), фильтр `status`
  (`new`/`partially_shipped`/`shipped`/`delivered`), пагинация
  `page`/`pageSize`. Статус `delivered` в этой фазе всегда даёт пустую
  страницу.
- `GET /api/v1/orders/{orderId}` — один заказ; seller видит только свои
  позиции и не видит PII; courier → `403`.

Явно переданный `customerId`/`sellerId` должен совпадать с аутентифицированной
идентичностью, иначе — `403`; фактический фильтр всё равно берётся из identity.

---

## Требования

- Docker + Docker Compose (с Linux-движком для testcontainers)
- Python 3.12
- [`uv`](https://docs.astral.sh/uv/)

---

## Быстрый старт

```powershell
# 1. Поднять инфраструктуру (Kafka + Postgres + Kafka UI + Schema Registry)
cd E:\githab\PythonEE
docker compose up -d

# 2. Установить зависимости (из корня workspace)
uv sync

# 3. Прогнать миграции
cd core
$env:DATABASE_URL = "postgresql+asyncpg://python-ee:python-ee@localhost:5432/python-ee"
uv run alembic -c alembic.ini upgrade head
