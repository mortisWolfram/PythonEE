# ADR-0009: Транспорт BFF ↔ core

**Status:** Accepted — 2026-11-27
**Amends:** ADR-0002 (Kafka backbone) — добавляет исключение для read-only запросов

## Context

Исходная архитектура (`doc/architecture.md`) говорит: вся интеграция — через
Kafka, read-сторона — материализованные проекции, клиент читает их через
query-API. На практике в MVP:

- `bff-kit` пуст, Kafka-клиента для BFF нет;
- read-моделей и проекций нет;
- нужны простые фильтры/пагинация для каталога, заказов продавца,
  доставок курьера;
- Kafka request-reply усложняет таймауты, корреляцию и replay.

Нужно выбрать транспорт для MVP и зафиксировать scope `bff-kit`.

## Decision

### 1. Write path — только Kafka

BFF публикует команды в Kafka (`orders.commands.*`, `delivery.commands.*`,
`catalog.commands.*`) с единым конвертом. BFF не вызывает write-HTTP
эндпоинты ядра.

### 2. Read path — внутренний HTTP read API ядра

BFF читает данные через **read-only HTTP API** ядра (`/api/v1/...`).
Это исключение из «вся интеграция через Kafka», потому что:

- чтение не меняет состояние;
- нужны пагинация, фильтры и сортировка, которые дешевле сделать в SQL;
- MVP не тянет проекции/read-БД;
- HTTP-контракт проще тестировать и отлаживать.

Read API — **внутренний**: доступен только BFF в приватной сети, не
публикуется наружу. Публичный контракт — OpenAPI BFF.

Эндпоинты read API (подробно — `doc/contracts/core-read-api.md`):

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/v1/catalog/products` | список товаров (page/pageSize/sellerId/q) |
| GET | `/api/v1/catalog/products/{productId}` | карточка товара |
| GET | `/api/v1/orders/{orderId}` | заказ (с проверкой видимости) |
| GET | `/api/v1/orders/{orderId}/status` | лёгкий snapshot для SSE |
| GET | `/api/v1/orders` | список заказов (customerId/sellerId/status) |
| GET | `/api/v1/deliveries` | список доставок (courierId/status) |
| GET | `/api/v1/deliveries/{deliveryId}` | карточка доставки |

Идентичность передаётся заголовками `X-User-Id`, `X-User-Role`,
`X-Tenant-Id`; ядро проверяет владение (`customer_id`, `seller_id`,
`courier_id`).

### 3. Realtime — SSE из BFF

- BFF подписан на `orders.events.order-status-changed.v1`.
- Публичный endpoint: `GET /customer/orders/{orderId}/stream`
  (`text/event-stream`).
- При подключении BFF сначала читает актуальный статус через read API
  (авторизация + snapshot), затем стримит изменения.
- `Last-Event-ID` = `version`; при реконнекте BFF отдаёт snapshot и
  продолжает поток. Heartbeat — каждые 15 секунд.
- Fallback — polling `GET /customer/orders/{orderId}`.
- WebSocket в MVP не используем (SSE проще, достаточно для one-way push).
- Мультиинстансность: в MVP один инстанс BFF на кабинет; при масштабировании
  — уникальная consumer group на инстанс (broadcast) или Redis pub/sub.

### 4. Scope `bff-kit` (MVP)

**Входит:**

- FastAPI app factory + lifespan;
- настройки (pydantic-settings);
- загрузка и валидация `client-manifest.yaml`;
- auth-stub: `X-User-Id`, `X-User-Role`, `X-Tenant-Id` + проверка capability;
- HTTP-клиент к core read API (`httpx.AsyncClient`, таймауты, retry);
- Kafka producer для команд (aiokafka + `EventEnvelope` + ключ агрегата);
- `Idempotency-Key` → `messageId` (идемпотентность retry);
- SSE helper + Kafka consumer для realtime;
- единый формат ошибок (RFC 7807 `application/problem+json`);
- `/health`, `/ready`, структурные логи, `X-Request-Id`/`correlationId`;
- маппинг core-ошибок в HTTP-коды.

**Не входит (MVP):**

- UI/фронтенды;
- OAuth/OIDC/JWT-валидация (только stub-заголовки);
- service discovery, mTLS, rate limiting, audit;
- Schema Registry/Protobuf;
- собственная read-БД/проекции;
- Kafka request-reply (`replies` в manifest — зарезервировано, не используется).

### 5. Manifest

`kafka.replies` остаётся в схеме для будущего request-reply, но в MVP
должен быть пустым. `read_models` описывает публичные read-endpoints BFF,
которые проксируются в core read API.

## Alternatives considered

| Вариант | Почему нет в MVP |
|---|---|
| Kafka request-reply для чтения | Сложные таймауты, корреляция, replay, нет преимуществ для простых SELECT |
| Материализованные read-модели в BFF | Нужны проекции, идемпотентные upsert'ы, rebuild, больше кода |
| Прямой доступ BFF к БД ядра | Нарушает границы, безопасность, миграции |
| GraphQL | Оверкилл для трёх простых кабинетов |
| WebSocket | SSE достаточен для one-way статусов; меньше инфраструктуры |

## Consequences

+ Быстрый MVP: простой read path без проекций
+ Один публичный контракт (OpenAPI BFF) и один внутренний (core read API)
+ Realtime на SSE без WebSocket-инфраструктуры
- Два канала (Kafka + HTTP) — нужна дисциплина «HTTP только read»
- Read API ядра становится зависимостью BFF; нужен versioning
- Eventual consistency: после POST заказа статус появляется с задержкой
- При росте нагрузки read API может стать узким местом → перейти на проекции

## Related

- ADR-0002 (Kafka backbone)
- ADR-0007 (статусы)
- ADR-0008 (delivery)
- `doc/architecture.md` §7–§10
- `doc/contracts/bff-openapi.yaml`
- `doc/contracts/core-read-api.md`
- `doc/contracts/manifest.schema.json`
