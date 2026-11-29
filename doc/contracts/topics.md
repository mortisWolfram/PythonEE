# Kafka topics (MVP)

Канонический список топиков, ключей, producer'ов и consumer'ов.
Источник истины для `infra/kafka/create-topics.sh` и contract-тестов.

## 1. Именование

```
{domain}.{kind}.{name}.v{major}
```

- `kind`: `commands` | `events` | `dlq`.
- `major` — версия контракта; ломающее изменение → новый топик.
- DLQ: `{source_topic}.dlq.v1` (суффикс добавляется к полному имени).

## 2. Каталог топиков

| Топик | Partitions | Key | Producer | Consumers | Retention |
|---|---:|---|---|---|---|
| `catalog.commands.create-product.v1` | 3 | `sellerId` | `seller-bff` | `core.catalog` | 7d |
| `orders.commands.create.v1` | 6 | `orderId` | `customer-bff` | `core.orders` | 7d |
| `orders.commands.ship.v1` | 6 | `orderId` | `seller-bff` | `core.orders` | 7d |
| `delivery.commands.mark-delivered.v1` | 3 | `deliveryId` | `courier-bff` | `core.delivery` | 7d |
| `orders.events.order-placed.v1` | 6 | `orderId` | `core.orders` | `notifications`, `core.delivery` (address projection) | 30d |
| `orders.events.order-shipped.v1` | 6 | `orderId` | `core.orders` | `notifications`, `core.delivery` | 30d |
| `orders.events.order-status-changed.v1` | 6 | `orderId` | `core.orders` | `customer-bff` realtime; future read models | 30d |
| `delivery.events.delivery-assigned.v1` | 3 | `deliveryId` | `core.delivery` | `courier-bff` | 30d |
| `delivery.events.delivery-completed.v1` | 3 | `deliveryId` | `core.delivery` | `core.orders` | 30d |

DLQ для каждого source-топика: 1 партиция, retention 30d.

> Локально replication factor = 1. В production — ≥ 3.

## 3. Consumer groups

| Consumer | Group id | Топики |
|---|---|---|
| `core.orders` create | `python-ee-core.orders.create` | `orders.commands.create.v1` |
| `core.orders` ship | `python-ee-core.orders.ship` | `orders.commands.ship.v1` |
| `core.orders` delivery-completed | `python-ee-core.orders.delivery-completed` | `delivery.events.delivery-completed.v1` |
| `core.catalog` create-product | `python-ee-core.catalog.create-product` | `catalog.commands.create-product.v1` |
| `core.delivery` order-placed | `python-ee-core.delivery.order-placed` | `orders.events.order-placed.v1` |
| `core.delivery` order-shipped | `python-ee-core.delivery.order-shipped` | `orders.events.order-shipped.v1` |
| `core.delivery` mark-delivered | `python-ee-core.delivery.mark-delivered` | `delivery.commands.mark-delivered.v1` |
| `notifications` order-placed | `python-ee-core.notifications.order-placed` | `orders.events.order-placed.v1` |
| `notifications` order-shipped | `python-ee-core.notifications.order-shipped` | `orders.events.order-shipped.v1` |
| `customer-bff` realtime | `customer-bff.realtime.<instance>` | `orders.events.order-status-changed.v1` |
| `courier-bff` realtime | `courier-bff.realtime.<instance>` | `delivery.events.delivery-assigned.v1` |

## 4. Синхронизация скрипта

`infra/kafka/create-topics.sh` синхронизирован с таблицей §2 (2026-11-27).
Скрипт идемпотентен (`--if-not-exists`), запускается через `kafka-init`
в `docker-compose.yml` или `make topics`. Синхронность проверяется в CI
скриптом `scripts/check_contracts.py`.

Устаревшие топики (`orders.commands.cancel.v1`, `orders.replies.v1`,
`orders.dlq.v1`) не создаются. Если они остались в локальном кластере
с прошлых запусков — удалить вручную:

```bash
docker compose exec kafka kafka-topics \
  --bootstrap-server localhost:9092 \
  --delete --topic orders.commands.cancel.v1
 ```
аналогично для orders.replies.v1, orders.dlq.v1


## 5. Ключи и порядок

- Ключ = ID агрегата, чтобы все сообщения по одному агрегату попадали
  в одну партицию и обрабатывались по порядку.
- `orders.commands.create` ключ `orderId`: BFF генерирует `orderId`
  детерминированно из `Idempotency-Key` (UUIDv5) и передаёт его в
  payload. Это даёт порядок по заказу и позволяет вернуть `202` сразу.
- `catalog.commands.create-product` ключ `sellerId`: `productId`
  генерируется в ядре, а `sellerId` известен BFF и обеспечивает порядок
  создания товаров в рамках продавца.
- Не менять ключ без ADR: это ломает порядок и партиционирование.

## 6. Retention и DLQ

- Команды: 7 дней (replay/повторная обработка).
- События: 30 дней (realtime/read models/аудит).
- DLQ: 30 дней, мониторинг роста.
- Автоматический replay в MVP отсутствует; разбор ручной.

## 7. Локальная проверка

```bash
docker compose exec -T kafka kafka-topics \
  --bootstrap-server localhost:9092 --list

docker compose exec -T kafka kafka-topics \
  --bootstrap-server localhost:9092 \
  --describe --topic orders.events.order-status-changed.v1
```
