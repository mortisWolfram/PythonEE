# Контракты событий и команд

Все сообщения Kafka состоят из **конверта** (`envelope.schema.json`) и
**payload** конкретного типа. Payload-схемы лежат в этой папке.

## Общие правила

- Wire-формат — JSON, camelCase, `null`-поля не сериализуются.
- Обязательные поля конверта: `messageId`, `correlationId`, `type`,
  `version`, `timestamp`, `producer`, `payload`.
- `messageId` — ключ идемпотентности consumer'а.
- `correlationId` — сквозной id бизнес-операции.
- `causationId` — `messageId` команды/события, вызвавшего сообщение.
- `tenantId` и `capabilities` — опциональные.
- Ключ Kafka-сообщения — ID агрегата (`orderId`, `deliveryId`,
  `customerId`). Исключение — `catalog.commands.create-product`
  (ключ `sellerId`, потому что `productId` генерируется в ядре).
- Версия — в имени топика (`.v1`). Ломающее изменение → `.v2`.
- Потребители игнорируют неизвестные поля payload (`extra="ignore"`),
  конверт — строгий (`extra="forbid"`).

## Каталог сообщений

| Тип | Направление | Топик | Payload schema | Ключ |
|---|---|---|---|---|
| `catalog.commands.create-product` | seller-bff → core.catalog | `catalog.commands.create-product.v1` | `catalog.commands.create-product.v1.schema.json` | `sellerId` |
| `orders.commands.create` | customer-bff → core.orders | `orders.commands.create.v1` | `orders.commands.create.v1.schema.json` | `orderId` |
| `orders.commands.ship` | seller-bff → core.orders | `orders.commands.ship.v1` | `orders.commands.ship.v1.schema.json` | `orderId` |
| `delivery.commands.mark-delivered` | courier-bff → core.delivery | `delivery.commands.mark-delivered.v1` | `delivery.commands.mark-delivered.v1.schema.json` | `deliveryId` |
| `orders.events.order-placed` | core.orders → | `orders.events.order-placed.v1` | `orders.events.order-placed.v1.schema.json` | `orderId` |
| `orders.events.order-shipped` | core.orders → | `orders.events.order-shipped.v1` | `orders.events.order-shipped.v1.schema.json` | `orderId` |
| `orders.events.order-status-changed` | core.orders → | `orders.events.order-status-changed.v1` | `orders.events.order-status-changed.v1.schema.json` | `orderId` |
| `delivery.events.delivery-assigned` | core.delivery → | `delivery.events.delivery-assigned.v1` | `delivery.events.delivery-assigned.v1.schema.json` | `deliveryId` |
| `delivery.events.delivery-completed` | core.delivery → | `delivery.events.delivery-completed.v1` | `delivery.events.delivery-completed.v1.schema.json` | `deliveryId` |

## Пример конверта

```json
{
  "messageId": "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f",
  "correlationId": "1f1f1f1f-1f1f-4f1f-8f1f-1f1f1f1f1f1f",
  "causationId": "2f2f2f2f-2f2f-4f2f-8f2f-2f2f2f2f2f2f",
  "type": "orders.commands.create",
  "version": 1,
  "timestamp": "2026-11-27T10:00:00Z",
  "producer": "customer-bff",
  "tenantId": "tenant-1",
  "capabilities": ["orders.order.create"],
  "payload": {
    "orderId": "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f",
    "customerId": "3f3f3f3f-3f3f-4f3f-8f3f-3f3f3f3f3f3f",
    "items": [
      {
        "productId": "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f",
        "quantity": 2
      }
    ],
    "deliveryAddress": {
      "country": "RU",
      "city": "Москва",
      "street": "Тверская",
      "building": "1",
      "apartment": "10",
      "postalCode": "101000"
    },
    "recipient": {
      "name": "Иван Иванов",
      "phone": "+79990000000"
    }
  }
}
```

## Валидация

- Схемы — JSON Schema 2020-12.
- CI (Phase 1) проверяет примеры сообщений против схем.
- Runtime-валидация payload — Pydantic DTO в presentation-слое.
- Contract-тесты обязательны для каждого нового типа сообщения.
