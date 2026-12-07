# Архитектура PythonEE (MVP)

> Модульное ядро, event-driven интеграция через Apache Kafka,
> три клиентских BFF и read-only HTTP API для чтения.
>
> **Версия:** 2.1 (MVP, as-built Phase 6/7)
> **Статус:** Accepted for MVP implementation
> **Дата:** 2026-11-27
> **As-built:** 2026-12-06 — read path, BFF, realtime hub (ADR-0012);
> §8/§12/§15 приведены к фактической реализации.
> **Предыдущая версия:** 1.0 Draft (2026-10-20) — переработана под MVP

## Содержание

- [1. Цели и границы](#1-цели-и-границы)
- [2. Архитектурные драйверы](#2-архитектурные-драйверы)
- [3. Контекст системы](#3-контекст-системы)
- [4. Контейнеры и модули](#4-контейнеры-и-модули)
- [5. Доменная модель](#5-доменная-модель)
- [6. Kafka-интеграция](#6-kafka-интеграция)
- [7. Read path](#7-read-path)
- [8. Realtime](#8-realtime)
- [9. Auth и tenancy](#9-auth-и-tenancy)
- [10. BFF ↔ core](#10-bff--core)
- [11. Сквозные сценарии](#11-сквозные-сценарии)
- [12. Отказоустойчивость](#12-отказоустойчивость)
- [13. Наблюдаемость](#13-наблюдаемость)
- [14. Развёртывание](#14-развёртывание)
- [15. Текущее состояние и цель MVP](#15-текущее-состояние-и-цель-mvp)
- [16. Безопасность и PII](#16-безопасность-и-pii)
- [17. Риски и открытые вопросы](#17-риски-и-открытые-вопросы)
- [18. Индекс ADR](#18-индекс-adr)
- [Приложение A. Направления развития](#приложение-a-направления-развития)

---

## 1. Цели и границы

### 1.1. Цель MVP

Покупатель видит каталог, кладёт товар в корзину, оформляет заказ.
Продавец видит заказ и меняет его статус. Курьер видит назначенный заказ
и отмечает доставку. Покупатель видит статус заказа в реальном времени.

Полный контракт — [`mvp-scope.md`](./mvp-scope.md).

### 1.2. Входит в MVP

- Каталог: список и карточка товара.
- Корзина на клиенте; checkout через BFF.
- Заказ: создание, отгрузка продавцом, доставка курьером.
- Статусы `new → partially_shipped → shipped → delivered`.
- Read-only HTTP API ядра для BFF.
- Realtime-статус через SSE.
- Auth-stub на заголовках (без логина/регистрации).
- JSON-контракты и contract-тесты.

### 1.3. Не входит в MVP

- Оплата, возвраты, сверки.
- Отзывы, рейтинги, чат поддержки.
- Аналитика и отчёты.
- Мультитенантность и white-label.
- Уведомления (email/push) как продуктовый сценарий.
- Админ-панель, ручной диспетчер.
- Мобильные приложения.
- Schema Registry/Protobuf.
- Kafka request-reply.
- Резервирование остатков.
- Отмена заказа.

> Модуль `notifications` существует в коде как log-sink, но в MVP-контракт
> не входит. Его наличие не расширяет scope.

---

## 2. Архитектурные драйверы

| Драйвер | Как достигаем |
|---|---|
| Слабая связанность | Kafka-команды/события, модульные границы, import-linter |
| Расширяемость клиентов | BFF + manifest + capability-модель |
| Надёжность | Transactional Outbox, идемпотентность, DLQ |
| Асинхронность | Write path через Kafka, 202 Accepted |
| Простой read path | Внутренний HTTP read API ядра |
| Реальное время | SSE из BFF: snapshot core read API + live `order-status-changed` через in-memory hub |
| Эволюция контрактов | Версионирование топиков, JSON Schema, ADR |
| Скорость MVP | Минимум инфраструктуры: без SR, без read-БД, без WebSocket |

---

## 3. Контекст системы

```mermaid
flowchart LR
    Customer[Customer SPA] --> CustomerBFF[Customer BFF]
    Seller[Seller SPA] --> SellerBFF[Seller BFF]
    Courier[Courier SPA] --> CourierBFF[Courier BFF]

    CustomerBFF -->|commands| Kafka[(Kafka)]
    SellerBFF -->|commands| Kafka
    CourierBFF -->|commands| Kafka

    Kafka -->|commands| Core[CORE modular monolith]
    Core -->|events| Kafka
    Kafka -->|events| CustomerBFF
    Kafka -->|events| SellerBFF
    Kafka -->|events| CourierBFF

    CustomerBFF -->|read-only HTTP| Core
    SellerBFF -->|read-only HTTP| Core
    CourierBFF -->|read-only HTTP| Core

    Core --> Postgres[(Postgres)]
    Core -->|outbox relay| Kafka
```

**Ключевое правило:**

- **Write path** — только Kafka.
- **Read path** — только внутренний HTTP read API ядра.
- **Realtime** — SSE из BFF: snapshot из core read API + Kafka-события,
  разложенные in-memory hub'ом (ADR-0012).

---

## 4. Контейнеры и модули

### 4.1. Ядро (Core)

Модульный монолит: один процесс, один event loop, одна БД.
Модули — bounded contexts; прямой импорт внутренних классов другого
модуля запрещён (кроме shared и application-портов).

| Модуль | Ответственность | Статус в MVP |
|---|---|---|
| `identity` | Пользователи, роли, capabilities | Домен есть; API/auth — stub |
| `catalog` | Товары, цены, остатки | Запись `create-product`; чтение — read API |
| `orders` | Заказ, позиции, статусы, отгрузка | Create/ship/deliver/read реализованы |
| `delivery` | Доставка, назначение курьера | Реализован (ADR-0008; миграция 0005) |
| `notifications` | Реакция на события (log-sink) | Вне MVP-контракта |
| `payments` | Платежи | Out of scope, пустой модуль |

### 4.2. Клиентские BFF

| BFF | Роль | Публичный префикс | Статус |
|---|---|---|---|
| `customer-bff` | Покупатель | `/customer` | Реализован: каталог, checkout, orders, SSE |
| `seller-bff` | Продавец | `/seller` | Реализован: orders, ship |
| `courier-bff` | Курьер | `/courier` | Реализован: deliveries, delivered |

BFF не содержит бизнес-правил: валидирует вход, проверяет capability,
публикует команды, читает core read API, стримит события.

### 4.3. Общие пакеты

- `packages/bff-kit` — общий рантайм BFF (см. §10.3).
- `packages/python-ee-common` — общие примитивы (пока пуст).

### 4.4. Инфраструктура

- Kafka (KRaft) — backbone.
- Postgres — состояние ядра.
- Schema Registry — контейнер есть, **не используется** (ADR-0011).
- Kafka UI — отладка.
- Docker Compose — локальный запуск.

### 4.5. Слои модуля

| Слой | Назначение | Зависимости |
|---|---|---|
| Domain | Сущности, агрегаты, VO, доменные события | Нет внешних |
| Application | Командные хендлеры, Unit of Work, порты | Domain |
| Infrastructure | SQLAlchemy, Kafka, Outbox, idempotency | Application/Domain |
| Presentation | Kafka-консьюмеры, DTO, маппинг | Application |

Правило: **Presentation → Application → Domain**. Infrastructure
реализует порты. `import-linter` проверяет слои и чистоту домена.

---

## 5. Доменная модель

### 5.1. Order

`Order` — aggregate root; `OrderItem` — сущность внутри агрегата.
Границы и инварианты — ADR-0006.

Ключевые поля:

- `id`, `customerId`, `tenantId`
- `items[]`: `productId`, `sellerId`, `name` (snapshot), `quantity`,
  `unitPrice`, `shipped`
- `status`, `createdAt`, `shippedAt`, `deliveredAt`
- `deliveryAddress`, `recipient` (snapshot, ADR-0010)
- `version` (оптимистическая блокировка)

### 5.2. Delivery

`Delivery` — aggregate root модуля `delivery` (ADR-0008):

- `deliveryId`, `orderId` (unique)
- `courierId`, `status`
- `address`, `recipient` (snapshot)
- `createdAt`, `assignedAt`, `pickedUpAt`, `deliveredAt`
- `version`

Статусы: `pending_assignment`, `assigned`, `picked_up`, `delivered`,
`failed` (резерв).

### 5.3. Статусная модель заказа

Канонические статусы (ADR-0007):

```mermaid
stateDiagram-v2
    [*] --> new: order-placed
    new --> partially_shipped: ship (часть позиций)
    new --> shipped: ship (все позиции)
    partially_shipped --> shipped: ship (последняя позиция)
    shipped --> delivered: delivery-completed
    delivered --> [*]
```

- `new` — создан, ничего не отгружено.
- `partially_shipped` — часть позиций отгружена.
- `shipped` — все позиции отгружены.
- `delivered` — доставка завершена.

Создание заказа публикует `order-placed`; последующие переходы —
`order-status-changed`. `delivered` ставит `orders` по событию
`delivery-completed`, не курьер и не BFF напрямую.

### 5.4. Catalog

`Product`: `id`, `sellerId`, `name`, `price` (Money), `quantity`,
`tenantId`. В MVP запись — через `catalog.commands.create-product.v1`;
чтение — через core read API.

### 5.5. Identity

`User`: `id`, `email`, `role`, `capabilities`, `isActive`, `tenantId`.
Роли домена: `customer`, `seller`, `courier`, `admin`, `support`;
в MVP используются только `customer`, `seller`, `courier`.
Capabilities — гранулярные права (`orders.order.ship.own` и т.п.).

---

## 6. Kafka-интеграция

### 6.1. Именование

```
{domain}.{kind}.{name}.v{major}
```

`kind`: `commands` | `events` | `dlq`.
Примеры:

- `orders.commands.create.v1`
- `orders.events.order-placed.v1`
- `delivery.events.delivery-completed.v1`
- `orders.commands.ship.v1.dlq.v1`

### 6.2. Конверт

Единый `EventEnvelope` (wire — camelCase):

```json
{
  "messageId": "b1e5…",
  "correlationId": "a3c2…",
  "causationId": "f9d1…",
  "type": "orders.commands.create",
  "version": 1,
  "timestamp": "2026-11-27T10:00:00Z",
  "producer": "customer-bff",
  "tenantId": "tenant-42",
  "capabilities": ["orders.order.create"],
  "payload": { "customerId": "…", "items": [] }
}
```

Обязательные поля: `messageId`, `correlationId`, `type`, `version`,
`timestamp`, `producer`, `payload`. `causationId`, `tenantId`,
`capabilities` — опциональные. Схема —
`doc/contracts/events/envelope.schema.json`.

### 6.3. Топики

Полный каталог — [`contracts/topics.md`](./contracts/topics.md).

| Топик | Key | Producer | Consumer |
|---|---|---|---|
| `catalog.commands.create-product.v1` | `sellerId` | seller-bff | core.catalog |
| `orders.commands.create.v1` | `orderId` | customer-bff | core.orders |
| `orders.commands.ship.v1` | `orderId` | seller-bff | core.orders |
| `delivery.commands.mark-delivered.v1` | `deliveryId` | courier-bff | core.delivery |
| `orders.events.order-placed.v1` | `orderId` | core.orders | notifications, core.delivery (проекция адреса) |
| `orders.events.order-shipped.v1` | `orderId` | core.orders | notifications, core.delivery |
| `orders.events.order-status-changed.v1` | `orderId` | core.orders | customer-bff realtime; future read models |
| `delivery.events.delivery-assigned.v1` | `deliveryId` | core.delivery | courier-bff |
| `delivery.events.delivery-completed.v1` | `deliveryId` | core.delivery | core.orders |

DLQ: `{source_topic}.dlq.v1` (например,
`orders.commands.create.v1.dlq.v1`).

### 6.4. Партиционирование и порядок

- Ключ = ID агрегата: `orderId`, `deliveryId`, `customerId`.
- `orders.commands.create` использует `orderId`, который BFF генерирует
  детерминированно из `Idempotency-Key` (UUIDv5).
- Исключение — `catalog.commands.create-product`: `productId`
  генерируется в ядре, поэтому ключ — `sellerId` (порядок в рамках
  продавца).
- Порядок гарантируется в рамках ключа/партиции.
- MVP: 3–6 партиций на топик, replication factor 1 (локально).
- Увеличение партиций меняет маппинг ключей — планировать заранее.

### 6.5. Transactional Outbox

1. В одной транзакции с изменением агрегата пишем `outbox_messages`.
2. `OutboxRelay` поллит непубликованные записи и отправляет в Kafka.
3. После успешной отправки — `published_at`.
4. Гарантия: at-least-once; возможны дубли при падении между send и
   mark. Потребители обязаны быть идемпотентными.
5. `attempts`/`last_error`; после `max_attempts` запись остаётся
   неопубликованной и требует ручного разбора (MVP).

### 6.6. Идемпотентность

- Таблица `processed_messages` (Postgres). Ключ — `messageId`, пространство
  имён — консьюмер: `uuid5(scope, messageId)`, где `scope` совпадает с
  суффиксом consumer group (`delivery.order-placed`,
  `notifications.order-placed`, …). Это обязательно, потому что на один
  топик подписаны независимые консьюмеры (проекция доставки и уведомления):
  при глобальном ключе первый обработавший событие помечал бы его, а
  остальные молча пропускали.
- Consumer: `is_processed` → skip + commit; иначе handler →
  `mark_processed` → commit.
- Ограничение: `mark_processed` вне транзакции handler'а; падение между
  commit handler'а и `mark_processed` может привести к повторному
  выполнению. В MVP компенсируется идемпотентными операциями
  (upsert/проверка статуса). Future: писать idempotency в тот же UoW.

### 6.7. DLQ и retry

Текущее поведение (`shared/kafka/consumer.py`):

| Ситуация | Действие |
|---|---|
| Ошибка десериализации | raw bytes → `{topic}.dlq.v1`, commit |
| Ошибка handler'а | raw bytes → DLQ, commit |
| Ошибка idempotency store (БД недоступна) | не commit, backoff, redelivery |
| Дубликат `messageId` | skip, commit |
| Ошибка публикации в DLQ | log, commit (best-effort) |

DLQ-сообщение: исходные bytes, тот же key, header `x-error`
(до 1000 символов). Автоматического replay в MVP нет.

Future: retry-топик с экспоненциальным backoff, счётчик попыток,
DLQ UI/алерты.

### 6.8. Сериализация и эволюция

- MVP: JSON, camelCase, `exclude_none`, JSON Schema 2020-12.
- Версия — в имени топика (`.v1`).
- Обратно совместимые изменения — только добавление опциональных полей.
- Ломающее изменение — новый топик `.v2`.
- Schema Registry/Protobuf — out of scope MVP (ADR-0011).

---

## 7. Read path

### 7.1. CQRS-lite

В MVP нет отдельных read-БД и материализованных проекций для всех
запросов. Вместо этого:

- ядро предоставляет **внутренний read-only HTTP API**;
- BFF проксирует/агрегирует его в публичный OpenAPI;
- в `delivery` есть проекция адреса из `order-placed` (ADR-0008), но
  **BFF не хранит persistent read-модель**: realtime-hub держит только
  live-подписчиков (ADR-0012), snapshot читается из ядра.

Это осознанный компромисс: быстрый MVP без projection-инфраструктуры.
При росте нагрузки — перейти на проекции (см. Приложение A).

### 7.2. Эндпоинты core read API

| Метод | Путь | Параметры | Возвращает |
|---|---|---|---|
| GET | `/api/v1/catalog/products` | `page`, `pageSize`, `sellerId`, `q` | `CatalogPage` |
| GET | `/api/v1/catalog/products/{productId}` | — | `Product` |
| GET | `/api/v1/orders/{orderId}` | — | `Order` (с видимостью) |
| GET | `/api/v1/orders/{orderId}/status` | — | `OrderStatusSnapshot` |
| GET | `/api/v1/orders` | `customerId`, `sellerId`, `status`, `page`, `pageSize` | `OrderPage` |
| GET | `/api/v1/deliveries/{deliveryId}` | — | `Delivery` |
| GET | `/api/v1/deliveries` | `courierId`, `status`, `page`, `pageSize` | `DeliveryPage` |

Подробно — [`contracts/core-read-api.md`](./contracts/core-read-api.md).

### 7.3. Видимость

| Роль | Что видит |
|---|---|
| Customer | Свои заказы целиком; каталог |
| Seller | Заказы, где есть его позиции; **только свои позиции**; статус заказа; без адреса, телефона и общей суммы |
| Courier | Только свои доставки; адрес/получатель; состав заказа без цен |

Проверка владения — в ядре (read API) и в BFF (defense in depth).

### 7.4. Read-after-write

- `POST` команды возвращает `202 Accepted` + `orderId`/`deliveryId`.
- Клиент либо подписывается на SSE, либо поллит `GET`.
- Целевая задержка появления статуса: p95 < 2 c локально.
- BFF не делает синхронный запрос в ядро для подтверждения записи.

### 7.5. Пагинация и ошибки

- `page` (1-based), `pageSize` (default 20, max 100).
- Ответ: `{items, page, pageSize, total}`.
- Ошибки — RFC 7807 (`application/problem+json`):
  `{type, title, status, detail, instance, traceId}`.

---

## 8. Realtime

### 8.1. Транспорт и контракт

- **SSE** (`text/event-stream`), не WebSocket (ADR-0009, ADR-0012).
- Endpoint: `GET /customer/orders/{orderId}/stream`
  ([`orders.py`](../clients/customer-bff/src/customer_bff/orders.py)).
- Один поток — один заказ; авторизация по `X-User-Id`/`X-User-Role`
  через capability `orders.order.read.own` (`bff-kit` auth-stub).
- Snapshot при подключении читается из **авторитетного** core read API:
  `GET /api/v1/orders/{orderId}/status`
  ([`http.py`](../core/src/modules/orders/presentation/http.py),
  [`read_dto.py`](../core/src/modules/orders/presentation/read_dto.py)).
- Ошибки авторизации/чтения до старта потока возвращаются как JSON
  RFC 7807 (`403`/`404`/`502`/`503`), а не как SSE-фрейм.

### 8.2. Событие

```json
{
  "orderId": "…",
  "status": "shipped",
  "fromStatus": "new",
  "changedAt": "2026-11-27T10:05:00Z",
  "version": 3
}
```

`event: status`, `id: <version>`. В snapshot-фрейме `fromStatus` может
отсутствовать (`exclude_none`). `version` — версия заказа из core;
она же используется для дедупликации и `Last-Event-ID`.

### 8.3. Жизненный цикл

```mermaid
sequenceDiagram
    participant U as Customer SPA
    participant B as Customer BFF
    participant H as OrderStatusHub
    participant R as Core read API
    participant K as Kafka

    U->>B: GET /customer/orders/{id}/stream (+ Last-Event-ID?)
    B->>R: GET /api/v1/orders/{id}/status
    R-->>B: snapshot (status, version, changedAt)
    B->>H: subscribe((tenantId, orderId))
    opt Last-Event-ID отсутствует или snapshot.version > Last-Event-ID
        B-->>U: event: status (snapshot)
    end
    loop пока соединение открыто
        K-->>B: order-status-changed
        B->>H: publish((tenantId, orderId), frame)
        H-->>B: bounded queue
        B-->>U: event: status (version > sent)
    end
    Note over B,U: heartbeat ": ping" каждые 15s
```

Подписка на hub создаётся **до** отправки snapshot, чтобы не потерять
событие, пришедшее сразу после чтения статуса.

### 8.4. Hub и Kafka-консьюмер

- [`OrderStatusHub`](../clients/customer-bff/src/customer_bff/realtime/hub.py) —
  in-memory fan-out в процессе BFF. Ключ — `(tenant_id or "", order_id)`:
  tenant входит в ключ, поэтому одинаковые `orderId` разных тенантов
  не пересекаются. Значение — набор `asyncio.Queue` на подписчика
  (по умолчанию 128 элементов).
- [`OrderStatusEventHandler`](../clients/customer-bff/src/customer_bff/realtime/consumer.py)
  валидирует payload `orders.events.order-status-changed.v1` и публикует
  `OrderStatusEvent` в hub; некорректные события логируются и
  игнорируются, не роняя консьюмер.
- Консьюмер запускается в `bff-kit.create_app`
  ([`app.py`](../packages/bff-kit/src/bff_kit/app.py)) из
  `kafka.subscribes` манифеста. Для каждого binding создаётся
  `KafkaEventConsumer`
  ([`kafka.py`](../packages/bff-kit/src/bff_kit/kafka.py)), задача
  стартует в lifespan и останавливается/дожидается при shutdown.
  Если binding объявлен, но handler не подключён — warning, приложение
  продолжает работать.
- Consumer group — `customer-bff.realtime.<instance>`
  ([`client-manifest.yaml`](../clients/customer-bff/client-manifest.yaml)).
  `create_app` подставляет `<instance>` (явный `instance_id` или
  `hostname-pid`). Уникальная группа на инстанс даёт **broadcast**:
  каждый инстанс получает все события, а hub раздаёт их только своим
  SSE-подписчикам.
- `auto_offset_reset="latest"`, commit после handler'а. Kafka-replay
  в MVP нет: при рестарте пропущенные события не доигрываются,
  актуальное состояние восстанавливается snapshot'ом.

### 8.5. Реконнект, дедупликация, backpressure

- `Last-Event-ID` парсится как `version`; невалидное значение
  игнорируется. Если заголовка нет или `snapshot.version >
  Last-Event-ID`, BFF отправляет snapshot; иначе сразу переходит к live.
- BFF хранит `sent = snapshot.version` и пропускает любые фреймы с
  `version <= sent`: защита от дублей/переупорядочивания после
  реконнекта.
- Bounded queue: если подписчик не успевает читать и очередь
  переполняется, hub удаляет его и кладёт close-sentinel; SSE-поток
  завершается, клиент переподключается и получает свежий snapshot.
  `publish` никогда не блокирует producer/consumer.
- Heartbeat `: ping` каждые 15 секунд
  (`_STREAM_HEARTBEAT_S` в `orders.py`).

### 8.6. Fallback polling

- Если SSE недоступен (прокси, сеть, лимит соединений), SPA поллит
  `GET /customer/orders/{orderId}` (тот же auth и видимость).
  Интервал — целевое поведение клиента (≈5 c); серверный endpoint
  уже реализован и не зависит от Kafka.
- Polling и SSE читают один авторитетный источник — core read API,
  поэтому статус согласован.

### 8.7. Мультиинстансность и границы P0

- P0: один процесс BFF на кабинет, hub локальный. Уникальная группа
  на инстанс уже обеспечивает доставку всех событий каждому инстансу,
  но hub не разделяется между процессами.
- При масштабировании: Redis pub/sub за тем же интерфейсом hub'а
  (P1, ADR-0012). SSE-подключение клиента живёт на одном инстансе;
  при его падении клиент переподключается и получает snapshot.
- Метрики (`subscriber_count`, overflow, consumer lag) — P1.

---

## 9. Auth и tenancy

### 9.1. MVP: auth-stub

Публичные BFF доверяют заголовкам, которые выставляет gateway/фронтенд
в dev-окружении:

| Заголовок | Обязателен | Пример |
|---|---|---|
| `X-User-Id` | да | UUID |
| `X-User-Role` | да | `customer` / `seller` / `courier` |
| `X-Tenant-Id` | нет | `tenant-42` |
| `X-Request-Id` | нет | UUID; BFF генерирует при отсутствии |

BFF:

1. Проверяет наличие/формат заголовков.
2. Проверяет capability для endpoint'а (manifest).
3. Подставляет `customerId`/`sellerId`/`courierId` в команду/запрос.
4. Не доверяет query/body для идентичности.

Ядро доверяет BFF во внутренней сети, но проверяет владение
(`customer_id`, `seller_id`, `courier_id`) и доменные инварианты.

### 9.2. Границы доверия

- Публичный интернет → BFF: auth-stub (MVP), позже OIDC/JWT.
- BFF → core read API: приватная сеть, заголовки идентичности.
- BFF → Kafka: SASL/SSL и ACL — future; в локальном MVP PLAINTEXT.
- Core → Postgres: приватная сеть.

### 9.3. Capability-модель

Capability — гранулярное право, например:

- `catalog.product.read`
- `orders.order.create`
- `orders.order.read.own`
- `orders.order.ship.own`
- `delivery.delivery.read.own`
- `delivery.delivery.complete.own`

BFF проверяет capability; ядро проверяет владение и доменные правила.
Манифест клиента — единственный источник списка capabilities
(см. `contracts/manifest.md`).

### 9.4. Future

- OIDC/JWT: `sub`, `roles`, `tenant`, `capabilities`.
- mTLS между BFF и core.
- Kafka ACL из manifest.
- Аудит команд.

---

## 10. BFF ↔ core

### 10.1. Write path

BFF публикует команду в Kafka:

1. Валидирует HTTP-запрос; для checkout/ship/delivered — pre-validation
   через core read API (существование, владение, статус, остаток).
2. Формирует `EventEnvelope` (`messageId` = `Idempotency-Key`).
3. Для создания заказа вычисляет `orderId = uuid5(Idempotency-Key)` и
   кладёт его в payload; ключ сообщения — `orderId`.
4. Публикует в топик с ключом агрегата.
5. Возвращает `202 Accepted` + `orderId`/URL статуса.

### 10.2. Read path

BFF вызывает core read API по HTTP:

- таймауты (например, 2 c), retry на idempotent GET;
- маппинг ошибок в RFC 7807;
- кэширование — future (в MVP без кэша).

### 10.3. Scope `bff-kit` (MVP)

**Входит:**

- FastAPI app factory + lifespan.
- Настройки (pydantic-settings).
- Загрузка/валидация `client-manifest.yaml`.
- Auth-stub + capability guard.
- HTTP-клиент core read API (`httpx`).
- Kafka producer команд (`aiokafka` + envelope).
- `Idempotency-Key` → `messageId`.
- SSE helper + Kafka consumer для realtime.
- RFC 7807 ошибки.
- `/health`, `/ready`, структурные логи, request/correlation id.

**Не входит:**

- UI/фронтенды.
- OAuth/OIDC/JWT.
- Service discovery, mTLS, rate limiting, audit.
- Schema Registry/Protobuf.
- Собственная read-БД/проекции.
- Kafka request-reply (`replies` зарезервировано).

### 10.4. Manifest

Схема — `contracts/manifest.schema.json`, описание —
`contracts/manifest.md`. Пример:

```yaml
name: customer
version: 0.1.0
role: customer
capabilities:
  - catalog.product.read
  - orders.order.create
  - orders.order.read.own
kafka:
  produces:
    - topic: orders.commands.create.v1
      type: orders.commands.create
  subscribes:
    - topic: orders.events.order-status-changed.v1
      type: orders.events.order-status-changed
  replies: []
read_models:
  - id: catalog_list
    method: GET
    path: /customer/catalog
    source: GET /api/v1/catalog/products
ui:
  theme: customer
  modules: [catalog, cart, orders]
  routes: [/catalog, /cart, /orders]
```

---

## 11. Сквозные сценарии

### 11.1. Checkout

```mermaid
sequenceDiagram
    participant U as Customer SPA
    participant B as Customer BFF
    participant K as Kafka
    participant O as Core Orders
    participant C as Core Catalog
    participant DB as Postgres

    U->>B: POST /customer/orders + Idempotency-Key
    B->>C: GET /api/v1/catalog/products/{id} (pre-validation)
    C-->>B: exists / availableQuantity
    B->>K: orders.commands.create.v1
    B-->>U: 202 {orderId, statusUrl}
    K->>O: command
    O->>C: resolve name/price/seller (in-process port, authoritative)
    C-->>O: name/price/seller/availability
    O->>DB: order + outbox (one tx)
    O-->>K: order-placed (outbox relay)
    K-->>B: order-status-changed (later transitions)
    B-->>U: SSE / polling
```

### 11.2. Отгрузка продавцом

```mermaid
sequenceDiagram
    participant S as Seller SPA
    participant SB as Seller BFF
    participant K as Kafka
    participant O as Core Orders
    participant D as Core Delivery

    S->>SB: POST /seller/orders/{id}/ship
    SB->>K: orders.commands.ship.v1
    SB-->>S: 202
    K->>O: command
    O->>O: order.ship(sellerId)
    O-->>K: order-shipped + order-status-changed
    K->>D: order-shipped
    D->>D: create Delivery + assign courier
    D-->>K: delivery-assigned
```

### 11.3. Доставка курьером

```mermaid
sequenceDiagram
    participant C as Courier SPA
    participant CB as Courier BFF
    participant K as Kafka
    participant D as Core Delivery
    participant O as Core Orders
    participant B as Customer BFF

    C->>CB: POST /courier/deliveries/{id}/delivered
    CB->>K: delivery.commands.mark-delivered.v1
    CB-->>C: 202
    K->>D: command
    D->>D: mark delivered
    D-->>K: delivery-completed
    K->>O: delivery-completed
    O->>O: status = delivered
    O-->>K: order-status-changed
    K-->>B: order-status-changed
    B-->>C: SSE status
```

### 11.4. Realtime

См. §8.3. BFF отдаёт snapshot из core `/status` при подключении, затем
hub стримит live-события `order-status-changed`; при реконнекте —
snapshot + `Last-Event-ID` (ADR-0012).

---

## 12. Отказоустойчивость

| Отказ | Поведение | Восстановление |
|---|---|---|
| Handler упал | Сообщение в DLQ, offset commit | Ручной разбор/replay (future) |
| Deserialization failed | Raw bytes в DLQ, commit | Ручной разбор |
| Postgres недоступен (idempotency) | Нет commit, backoff | Redelivery |
| Outbox send failed | `attempts++`, `last_error` | Повторный poll |
| Outbox crash после send | Дубликат в Kafka | Идемпотентный consumer |
| Delivery нет курьера | `pending_assignment` | Таймер/повторная попытка |
| BFF упал / SSE оборвался | Поток закрывается, hub теряет подписчиков | Рестарт, snapshot + `Last-Event-ID` |
| Core read API недоступен | BFF 503 | Retry/fallback |
| Kafka consumer lag / рестарт | Пропущенные события не реплеятся (`latest`) | Snapshot `/status` авторитетен |
| Медленный SSE-клиент | Очередь hub'а переполнена → disconnect | Реконнект + snapshot |
| Нет `status_changed_at` | `changedAt` для `partially_shipped` приблизителен | P1: миграция 0006 |
| Несколько инстансов BFF | Hub не разделяется между процессами | P1: Redis pub/sub |

**Realtime P1 (ADR-0012):**

- `status_changed_at` в `orders` (миграция 0006) — точный `changedAt`
  вместо эвристики `shipped_at`/`created_at`.
- Redis pub/sub для multi-instance fan-out.
- `fetch-event-source` на клиенте, если нужны заголовки
  (`Last-Event-ID`/auth) поверх SSE.
- Метрики: активные SSE-соединения, overflow подписчиков, consumer lag.

---

## 13. Наблюдаемость

- `structlog` (JSON в prod, human-readable локально).
- Обязательные поля логов: `message_id`, `correlation_id`, `topic`,
  `type`, `order_id`/`delivery_id`.
- OpenTelemetry-зависимости уже в `core`; экспортёр — future.
- Метрики (future): consumer lag, DLQ rate, outbox backlog, HTTP p95,
  SSE connections.
- `/health` — liveness; `/ready` — БД (и Kafka — future).

---

## 14. Развёртывание

### 14.1. Локально

```bash
docker compose up -d          # Kafka, Postgres, SR, Kafka UI
uv sync
cd core && uv run alembic upgrade head
cd core && uv run uvicorn main:app --reload
```

Топики создаются скриптом `infra/kafka/create-topics.sh`; состав
синхронизирован с `contracts/topics.md` и проверяется в CI.

### 14.2. Контейнеры

- `core` — FastAPI + consumers + outbox relay.
- `customer-bff`, `seller-bff`, `courier-bff` — отдельные контейнеры.
- `kafka-init` — создание топиков.
- Postgres, Kafka, Schema Registry (optional), Kafka UI.

### 14.3. CI

- `ruff`, `mypy`, `import-linter`, `pytest` для `core`.
- `ruff`/`mypy` для `clients/*` и `packages/*`.
- Contract-проверки (`scripts/check_contracts.py`): JSON Schema, OpenAPI,
  манифесты, топики.
- E2E на testcontainers (Kafka + Postgres).
- `docker compose config`/`build`.
- Phase 7: зелёный прогон на GitHub Actions — критерий выхода.

---

## 15. Текущее состояние и цель MVP

| Область | Сейчас (as-built) | Цель MVP | Фаза |
|---|---|---|---|
| Orders create/ship/deliver | Есть | Есть | 4–6 |
| Catalog write | Есть | Есть | — |
| Catalog read | Read API + customer BFF | Read API + BFF | 2–6 |
| Cart | Клиентская | Клиентская | 3 |
| Checkout | BFF → Kafka | BFF → Kafka | 3–6 |
| Order status read | Read API + BFF | Read API + BFF | 6 |
| Realtime | SSE + hub (snapshot/live) | SSE | 6–7 |
| Seller BFF | Сервис + endpoints | Сервис + endpoints | 4–6 |
| Courier BFF | Сервис + endpoints | Сервис + endpoints | 5–6 |
| Delivery | Модуль + миграция 0005 | Модуль + миграция | 5–6 |
| Auth | Stub-заголовки | Stub-заголовки | 1–3 |
| Read API | HTTP `/api/v1` | HTTP `/api/v1` | 2–6 |
| bff-kit | Рантайм BFF (producer, consumer, SSE) | Рантайм BFF | 1–6 |
| Contracts | JSON Schema + OpenAPI + проверки | JSON Schema + OpenAPI | 0–7 |
| Schema Registry | Контейнер (profile) | Не используется | — |
| Topics | Синхронизированы | Синхронизированы | 1 |
| E2E | Базовые сценарии (Phase 7 — полный §5) | Полный §5 | 7 |
| CI | Workspace + e2e + compose | Зелёный | 1–7 |

---

## 16. Безопасность и PII

- PII: адрес, имя, телефон получателя.
- Хранение: `orders` + `deliveries` (snapshot); доступ по роли.
- События: `order-placed` содержит адрес для проекции `delivery`;
  ограничить retention и доступ к топику.
- Логи: не логировать полный адрес/телефон; маскировать.
- Auth: stub-заголовки только для dev/MVP; production — OIDC/JWT + mTLS.
- Kafka: локально PLAINTEXT; production — SASL/SSL + ACL.
- SQL-инъекции: SQLAlchemy ORM/параметризованные запросы.
- Валидация: Pydantic DTO на границах.

---

## 17. Риски и открытые вопросы

| Риск/вопрос | Влияние | Решение |
|---|---|---|
| Oversell из-за отсутствия резервирования | Среднее | Принять в MVP; future reserve-stock |
| `partially_shipped` усложняет UI | Низкое | MVP-демо с одним продавцом; UI показывает детали |
| Eventual consistency | Низкое | SSE + polling; 202 |
| Один инстанс BFF для SSE | Среднее | P0 in-memory hub; unique group per instance; P1 Redis pub/sub (ADR-0012) |
| Нет Kafka-replay для SSE | Низкое | Snapshot `/status` при connect/reconnect (ADR-0012) |
| Приблизительный `changedAt` для `partially_shipped` | Низкое | P1: `status_changed_at` (миграция 0006) |
| PII в Kafka | Среднее | ACL/retention; не логировать |
| Read API — единая точка | Среднее | Индексы, кэш (future) |
| Нет retry перед DLQ | Низкое | Future retry-топик |
| Idempotency вне транзакции | Низкое | Идемпотентные операции; future UoW |

---

## 18. Индекс ADR

| ADR | Тема |
|---|---|
| [0001](./adr/0001-monorepo.md) | Monorepo |
| [0002](./adr/0002-kafka-backbone.md) | Kafka backbone |
| [0003](./adr/0003-walking-skeleton.md) | Walking skeleton |
| [0004](./adr/0004-kafka-client.md) | aiokafka |
| [0005](./adr/0005-di-approach.md) | DI |
| [0006](./adr/0006-orders-aggregate.md) | Границы Order |
| [0007](./adr/0007-order-status-model.md) | Статусная модель |
| [0008](./adr/0008-courier-delivery-model.md) | Delivery/курьер |
| [0009](./adr/0009-bff-core-integration.md) | BFF ↔ core |
| [0010](./adr/0010-cart-pricing-delivery-address.md) | Корзина/цена/адрес |
| [0011](./adr/0011-schema-registry.md) | JSON vs Schema Registry |
| [0012](./adr/0012-realtime-status-hub.md) | In-memory realtime status hub |

---

## Приложение A. Направления развития

Идеи из v1.0, которые **не входят в MVP**, но остаются ориентиром:

- **Материализованные read-модели** в BFF/отдельной read-БД вместо
  HTTP read API; rebuild из Kafka.
- **WebSocket** для двусторонних сценариев; SSE остаётся для статусов.
- **OIDC/JWT**, mTLS, Kafka ACL, аудит команд.
- **Schema Registry + Protobuf/Avro**, AsyncAPI-генерация.
- **Kafka request-reply** (`*.replies.v1`) для строго синхронных
  сценариев (аутентификация).
- **Мультитенантность/white-label**: `tenantId` в JWT и конверте,
  изоляция данных, темы.
- **Админ-панель/диспетчер**: ручное назначение курьеров, модерация,
  возвраты.
- **Frontend kit и генераторы BFF** (`copier`/`cookiecutter`).
- **Платежи, уведомления, отзывы, аналитика** — отдельные модули.
- **Retry-топики и DLQ UI**, автоматический replay.
- **Резервирование остатков** и сага отмены заказа.
