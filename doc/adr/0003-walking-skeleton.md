# ADR-0003: Walking skeleton first

**Status:** Accepted — 2026-10-20

## Context

Много архитектурных решений (Kafka, Outbox, manifest,
capability-модель). Хотим проверить их дёшево до того, как
накопится код.

## Decision

Первый этап — один тонкий сценарий (`create order`) через все слои.
Без catalog, payments, seller/courier BFF. Инфраструктура
(Outbox, idempotency, Schema Registry) вводится постепенно,
по мере необходимости.

Walking skeleton считается завершённым, когда:

1. Команда `orders.commands.create.v1` доходит до ядра.
2. Заказ сохраняется в Postgres.
3. Событие `orders.events.order-placed.v1` публикуется через Outbox.
4. Повторная команда с тем же `messageId` не создаёт дубль.
5. E2E-тест проходит на Kafka + Postgres testcontainers.

## Consequences

+ Раннее выявление интеграционных проблем
+ Быстрый фидбек
+ Понятный scope
- Часть «полной» архитектуры откладывается

## Related

- `doc/mvp-scope.md`
- ADR-0002 (Kafka backbone)
- `core/tests/e2e/test_order_flow.py`
