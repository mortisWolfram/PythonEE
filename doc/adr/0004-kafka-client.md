# ADR-0004: Kafka client — aiokafka

**Status:** Accepted — 2026-10-20
**Amended:** 2026-11-27 (Schema Registry/Protobuf отложены, см. ADR-0011)

## Context

Ядро — async-монолит: FastAPI + SQLAlchemy 2.0 async + async outbox relay + async consumers.
Нужен Kafka-клиент, который живёт в том же event loop, что и остальные I/O-операции.
Требования итерации: producer, consumer с ручным commit, keyed-сообщения, DLQ-публикация.

## Decision

Используем **aiokafka**.

## Alternatives considered

| Клиент | Плюсы | Минусы |
|---|---|---|
| **aiokafka** | native async, чистый Python, совпадает с async-стеком | нет встроенного Schema Registry, медленнее librdkafka |
| confluent-kafka | быстрый (librdkafka), богатый Schema Registry API | sync API → нужны потоки/executor, ломает async-модель |
| kafka-python | — | заброшен, не поддерживать |

## Consequences

- **Положительно:** единый event loop, простой graceful shutdown, тесты с testcontainers проще.
- **Отрицательно:** Schema Registry не подключён. В MVP используется JSON-сериализация
  (`shared/kafka/serializer.py`), поле `SCHEMA_REGISTRY_URL` зарезервировано.
  Protobuf/Schema Registry — следующая итерация (ADR-0011).
- **Производительность:** ниже, чем у librdkafka, но для каркаса и ожидаемых нагрузок — приемлемо.
  Пересмотреть при появлении реальных метрик.

## Related

- ADR-0002 (Kafka backbone)
- ADR-0011 (Schema Registry / JSON)
- `core/src/shared/kafka/producer.py`
- `core/src/shared/kafka/consumer.py`
