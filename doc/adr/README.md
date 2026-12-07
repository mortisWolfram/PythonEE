# Architecture Decision Records

Единая папка ADR. Нумерация сквозная и уникальная.
Формат: `NNNN-kebab-case-title.md`.

## Индекс

| ADR | Тема | Статус |
|---|---|---|
| [0001](./0001-monorepo.md) | Monorepo | Accepted |
| [0002](./0002-kafka-backbone.md) | Kafka как интеграционная шина | Accepted, amended |
| [0003](./0003-walking-skeleton.md) | Walking skeleton first | Accepted |
| [0004](./0004-kafka-client.md) | Kafka client — aiokafka | Accepted, amended |
| [0005](./0005-di-approach.md) | DI — plain factory functions | Accepted |
| [0006](./0006-orders-aggregate.md) | Границы агрегата Order | Accepted, amended |
| [0007](./0007-order-status-model.md) | Статусная модель заказа | Accepted |
| [0008](./0008-courier-delivery-model.md) | Назначение курьера и Delivery | Accepted |
| [0009](./0009-bff-core-integration.md) | Транспорт BFF ↔ core | Accepted |
| [0010](./0010-cart-pricing-delivery-address.md) | Корзина, цена, адрес доставки | Accepted |
| [0011](./0011-schema-registry.md) | JSON vs Schema Registry в MVP | Accepted |
| [0012](./0012-realtime-status-hub.md) | In-memory realtime status hub | Accepted, amends 0009 |

## Соглашения

- Один ADR — одно решение.
- Обязательные разделы: Status, Context, Decision, Alternatives,
  Consequences, Related.
- Принятый ADR не переписывается задним числом: изменения оформляются
  как `Amended`/`Superseded` со ссылкой.
- Ссылки на код и контракты — обязательны.
- Нумерация не переиспользуется.

## Как добавить ADR

1. Взять следующий свободный номер.
2. Создать `doc/adr/NNNN-title.md`.
3. Добавить строку в индекс.
4. Сослаться на ADR из `architecture.md`/`mvp-scope.md`, если нужно.
