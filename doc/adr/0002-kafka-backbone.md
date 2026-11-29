# ADR-0002: Kafka as integration backbone

**Status:** Accepted — 2026-10-20
**Amended:** 2026-11-27 (ADR-0009 — HTTP read API; ADR-0011 — JSON вместо Protobuf/Schema Registry в MVP)

## Context

Нужна слабая связанность ядра и клиентов, возможность добавлять
новые клиенты без изменений в ядре, устойчивость к сбоям.

## Decision

1. **Все изменяющие состояние интеграции** (BFF → ядро и модуль → модуль)
   идут через Apache Kafka. Команды — `{domain}.commands.{name}.v{major}`,
   события — `{domain}.events.{name}.v{major}`.
2. Каждое сообщение обёрнуто в единый конверт (`EventEnvelope`):
   `messageId`, `correlationId`, `causationId`, `type`, `version`,
   `timestamp`, `producer`, `tenantId`, `capabilities`, `payload`.
3. Ключ сообщения — ID агрегата (`orderId`, `productId`, `deliveryId`),
   чтобы сохранить порядок в рамках агрегата.
4. **Сериализация в MVP — JSON + JSON Schema** (`doc/contracts/events/`).
   Protobuf и Schema Registry отложены: см. ADR-0011. Исходная редакция
   этого ADR упоминала «Schema Registry + Protobuf» как обязательные —
   это решение пересмотрено для MVP.
5. **Синхронные read-only запросы** — явное исключение: BFF читает
   данные через внутренний HTTP read API ядра. Это не меняет состояние
   и не является интеграцией бизнес-логики. Обоснование и границы —
   ADR-0009.

## Consequences

+ Слабая связанность
+ Легко добавить клиента или модуль
+ Воспроизводимость событий (retention)
+ Read path не требует материализованных проекций в MVP
- Сложнее отладка (нужны инструменты: Kafka UI, трассировка)
- Нужна инфраструктура (Outbox, DLQ); Schema Registry пока не обязательна
- Два канала (Kafka + HTTP read API) требуют дисциплины: HTTP — только чтение

## Related

- ADR-0004 (aiokafka)
- ADR-0009 (BFF ↔ core)
- ADR-0011 (JSON vs Schema Registry)
- `doc/architecture.md` §6
- `doc/contracts/topics.md`
