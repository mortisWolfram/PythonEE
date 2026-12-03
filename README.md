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
clients/customer-bff/ покупатель
clients/seller-bff/   продавец
clients/courier-bff/  курьер
doc/                  архитектура, ADR, контракты
infra/kafka/          создание топиков
docker/               общий Dockerfile для Python-сервисов
```

## Быстрый старт

Требования: Docker, Python 3.12, [`uv`](https://docs.astral.sh/uv/).

```powershell
# 1. Поднять инфраструктуру, core и BFF (образы соберутся сами)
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
| core | http://localhost:8000 |
| customer-bff | http://localhost:8001 |
| seller-bff | http://localhost:8002 |
| courier-bff | http://localhost:8003 |
| Kafka UI | http://localhost:8090 |
| Kafka (external) | `localhost:9094` |
| Postgres | `localhost:5432` |

Топики создаются автоматически сервисом `kafka-init` при `docker compose up`.
Пересоздать/проверить вручную:

```powershell
docker compose run --rm kafka-init
```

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
```

## Известные ограничения MVP

- `X-Tenant-Id` приходит от клиента (auth-stub, не подписан).
- `GET /api/v1/orders/{orderId}/status` отложен до Phase 5 (SSE).
- `shippedAt` в `SellerOrder` — уровень заказа, per-seller timestamps — Phase 5.

## Документация

- [MVP scope](doc/mvp-scope.md)
- [Архитектура](doc/architecture.md)
- [ADR](doc/adr/README.md)
- [Контракты](doc/contracts/README.md)
- [Топики](doc/contracts/topics.md)
- [Клиентский манифест](doc/contracts/manifest.md)
