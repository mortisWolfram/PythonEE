# PythonEE

Event-driven MVP: каталог, заказы, продавец, доставка и статус заказа
в реальном времени. Ядро — модульный монолит на FastAPI + Kafka +
Postgres; три BFF-клиента (`customer`, `seller`, `courier`) — тонкий
HTTP-слой над ядром.

## Структура

```
core/                 ядро: identity, catalog, orders, delivery, notifications
packages/bff-kit/     общий рантайм BFF (манифест, auth-stub, Kafka, read API)
packages/python-ee-common/  общие примитивы
packages/frontend-kit/      общий React-рантайм SPA (API-клиент, auth, SSE, UI)
clients/customer-bff/ покупатель
clients/seller-bff/   продавец
clients/courier-bff/  курьер
frontends/customer-app/     SPA покупателя
frontends/seller-app/       SPA продавца
frontends/courier-app/      SPA курьера
tests/e2e/            Playwright: сквозной сценарий на compose
doc/                  архитектура, ADR, контракты
infra/kafka/          создание топиков
docker/               Dockerfile Python-сервисов и nginx для SPA
```

## Быстрый старт

Требования: Docker, Python 3.12, [`uv`](https://docs.astral.sh/uv/).

```powershell
# 1. Поднять инфраструктуру, core, BFF и SPA (образы соберутся сами)
docker compose up -d --build

# 2. Установить зависимости локально
uv sync --all-packages

# 3. Применить миграции (в compose это делает core-migrate)
cd core
uv run alembic -c alembic.ini upgrade head
cd ..

# 4. Проверить здоровье
curl http://localhost:8000/health   # core
curl http://localhost:8001/health   # customer-bff
curl http://localhost:8002/health   # seller-bff
curl http://localhost:8003/health   # courier-bff
```

| Сервис | Адрес |
|---|---|
| customer-app (SPA) | http://localhost:3000 |
| seller-app (SPA) | http://localhost:3001 |
| courier-app (SPA) | http://localhost:3002 |
| core | http://localhost:8000 |
| customer-bff | http://localhost:8001 |
| seller-bff | http://localhost:8002 |
| courier-bff | http://localhost:8003 |
| Kafka UI | http://localhost:8090 |
| Kafka (external) | `localhost:9094` |
| Postgres | `localhost:5432` |

SPA собираются в отдельные nginx-образы и проксируют `/customer`, `/seller`, `/courier`
в соответствующий BFF (`proxy_buffering off` — иначе SSE не доходит).

Топики создаются автоматически сервисом `kafka-init` при `docker compose up`.
Пересоздать/проверить вручную:

```powershell
docker compose run --rm kafka-init
```

## Фронтенд

Три SPA на Vite + React 18 + TypeScript, общий рантайм — `@python-ee/frontend-kit`.
Требования: Node.js 22+ и npm. В compose SPA доступны на 3000/3001/3002
(nginx + статика); для разработки удобнее Vite.

```powershell
npm ci

npm run dev:customer   # http://localhost:5173, proxy /customer → 8001
npm run dev:seller     # http://localhost:5174, proxy /seller   → 8002
npm run dev:courier    # http://localhost:5175, proxy /courier  → 8003
```

Гейты и тесты (из корня, нужен запущенный backend):

```powershell
npm run lint
npm run typecheck
npm run test            # Vitest: 143 теста
npm run build
npm run test:e2e        # Playwright: checkout → ship → delivered → SSE
```

`npm run test:e2e` сам поднимает три Vite-сервера и проверяет `/health` бэкенда,
затем идемпотентно сидирует демо-данные. На Windows используется установленный Chrome,
на Linux/CI — `npx playwright install --with-deps chromium`. Проверка production-сборки
за nginx (SSE через `proxy_buffering off`):

```powershell
$env:E2E_TARGET = 'compose'
npm run test:e2e
```

Демо-идентичности — в таблице ниже; в dev их можно вставить в `DevAuthBar`.

## Локальный запуск без контейнеров core/BFF

```powershell
# инфраструктура
docker compose up -d kafka kafka-init postgres

# core
cd core
$env:DATABASE_URL = "postgresql+asyncpg://python-ee:python-ee@localhost:5432/python-ee"
$env:KAFKA_BOOTSTRAP_SERVERS = "localhost:9094"
uv run uvicorn main:app --reload --port 8000

# BFF (в отдельном терминале)
$env:BFF_CORE_API_URL = "http://localhost:8000"
$env:BFF_KAFKA_BOOTSTRAP_SERVERS = "localhost:9094"
cd clients/customer-bff
uv run uvicorn customer_bff.main:app --reload --port 8001
```

## seller-bff (Phase 4)

- `GET /seller/orders` — список своих заказов;
- `GET /seller/orders/{orderId}` — один заказ без PII;
- `POST /seller/orders/{orderId}/ship` — `202`, обязательный `Idempotency-Key`,
  публикует `orders.commands.ship.v1`.

## Задачи

`Makefile` (Linux/macOS/WSL) и `tasks.ps1` (Windows) повторяют друг друга:

```powershell
.\tasks.ps1 up          # docker compose up -d --build
.\tasks.ps1 down        # docker compose down -v
.\tasks.ps1 migrate     # alembic upgrade head
.\tasks.ps1 topics      # создать/проверить топики
.\tasks.ps1 contracts   # проверить контракты и топики
.\tasks.ps1 test        # все тесты
.\tasks.ps1 test-bff    # bff-kit + клиенты
.\tasks.ps1 lint        # ruff + import-linter
.\tasks.ps1 typecheck   # mypy
.\tasks.ps1 check       # lint + typecheck + test
```

Если PowerShell блокирует выполнение скрипта:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tasks.ps1 test-bff
```

## Тесты

```powershell
uv run pytest -m "not integration and not e2e"   # без Docker
uv run pytest core/tests -m integration -v       # testcontainers
uv run pytest core/tests -m e2e -v               # полный сценарий
uv run python scripts/check_contracts.py         # контракты + топики
npm run test                                     # Vitest (143)
npm run test:e2e                                 # Playwright (compose + Vite)
```

## Сквозной сценарий (Phase 7)

Один заказ проходит весь путь: каталог → checkout → отгрузка продавцом →
автоназначение курьера → доставка. Скрипт печатает каждый шаг и завершается
с ненулевым кодом при первой ошибке или таймауте.

```powershell
docker compose up -d --build
# дождитесь healthy у core: docker compose ps
uv run python scripts/seed_demo.py
uv run python scripts/demo_flow.py
```

Стабильные демо-идентификаторы (`shared.demo.seed`) — их можно вставлять в
заголовки вручную:

| Роль | `X-User-Id` | `X-User-Role` |
|---|---|---|
| customer | `22222222-2222-4222-8222-222222222222` | `customer` |
| seller | `11111111-1111-4111-8111-111111111111` | `seller` |
| courier | `33333333-3333-4333-8333-333333333333` | `courier` |

Во всех запросах также передаётся `X-Tenant-Id: tenant-1`.

Ожидаемый вывод (сокращённо; id и время будут другими):

```
[1/7] BFF health checks
    customer-bff: HTTP 200
    seller-bff: HTTP 200
    courier-bff: HTTP 200

[2/7] customer catalog
    Widget: 10 available

[3/7] customer checkout
    orderId: 5f0c...

[4/7] wait for order creation
    customer order: new

[5/7] seller ships the order
    seller order: shipped

[6/7] courier delivers the order
    courier delivery: assigned
    deliveryId: 9a1e...
    courier delivery: delivered

[7/7] final customer order

Order summary
  orderId     5f0c...
  transitions  new -> shipped -> delivered
  new         2026-12-06T...
  shipped     2026-12-06T...
  delivered   2026-12-06T...

Demo finished successfully.
```

Полезные флаги: `--product-id`, `--quantity`, `--timeout`, `--seed`
(идемпотентный seed перед прогоном), `--database-url`.

Поток статусов в реальном времени (SSE) для созданного заказа:

```powershell
curl -N -H "X-User-Id: 22222222-2222-4222-8222-222222222222" `
  -H "X-User-Role: customer" -H "X-Tenant-Id: tenant-1" `
  http://localhost:8001/customer/orders/<orderId>/stream
```

## Известные ограничения MVP

- `X-Tenant-Id` приходит от клиента (auth-stub, не подписан).
- `changedAt`/`status_changed_at` — приблизительное время последнего перехода
  (P1: точная временная метка должна приходить из домена).
- SSE-хаб живёт в памяти одного инстанса BFF; для нескольких реплик нужен
  Redis pub/sub (P1).
- Браузерный `EventSource` не умеет произвольные заголовки, поэтому фронтенды
  используют `@microsoft/fetch-event-source` (P1).

## Документация

- [MVP scope](doc/mvp-scope.md)
- [Архитектура](doc/architecture.md)
- [Паспорт фронтенда](doc/frontend.md)
- [ADR](doc/adr/README.md)
- [Контракты](doc/contracts/README.md)
- [Топики](doc/contracts/topics.md)
- [Клиентский манифест](doc/contracts/manifest.md)
