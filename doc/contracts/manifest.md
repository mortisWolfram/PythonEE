# Client manifest

`clients/{name}-bff/client-manifest.yaml` — декларативное описание BFF.
Манифест — единственный источник правды для:

- роли и capabilities;
- Kafka produce/subscribe;
- публичных read-моделей (проксирование core read API);
- UI-модулей и маршрутов;
- проверки в CI и генерации документации.

Схема: [`manifest.schema.json`](./manifest.schema.json).

## 1. Поля

| Поле | Обязательно | Описание |
|---|---|---|
| `name` | да | `customer`, `seller`, `courier` |
| `version` | да | SemVer, например `0.1.0` |
| `role` | да | `customer` / `seller` / `courier` |
| `capabilities` | да | Гранулярные права |
| `kafka.produces` | да | Команды, которые публикует BFF |
| `kafka.subscribes` | да | События, на которые подписан BFF |
| `kafka.replies` | да | Зарезервировано; в MVP `[]` |
| `read_models` | нет | Публичные GET-эндпоинты → core read API |
| `ui` | нет | Тема, модули, маршруты |
| `features` | нет | Feature flags (future) |

## 2. Capability naming

```
{module}.{aggregate}.{action}[.own]
```

Примеры:

- `catalog.product.read`
- `orders.order.create`
- `orders.order.read.own`
- `orders.order.ship.own`
- `delivery.delivery.read.own`
- `delivery.delivery.complete.own`

Правила:

- BFF проверяет capability на endpoint.
- Ядро проверяет владение (`customer_id`/`seller_id`/`courier_id`)
  и доменные инварианты.
- Capability не заменяет проверку владения.

## 3. Kafka bindings

```yaml
kafka:
  produces:
    - topic: orders.commands.create.v1
      type: orders.commands.create
  subscribes:
    - topic: orders.events.order-status-changed.v1
      type: orders.events.order-status-changed
      group: customer-bff.realtime.<instance>
  replies: []
```

- `topic` и `type` должны совпадать с `contracts/topics.md` и
  `contracts/events/`.
- `replies` в MVP пуст: Kafka request-reply не используется (ADR-0009).

## 4. Read models

`read_models` описывает, какие публичные GET-эндпоинты BFF
проксирует в core read API:

```yaml
read_models:
  - id: catalog_list
    method: GET
    path: /customer/catalog
    source: GET /api/v1/catalog/products
  - id: order_by_id
    method: GET
    path: /customer/orders/{orderId}
    source: GET /api/v1/orders/{orderId}
```

В MVP BFF не хранит собственных проекций; `read_models` — декларация
маршрутов и источник для документации/тестов.

## 5. UI

```yaml
ui:
  theme: customer
  modules: [catalog, cart, orders]
  routes: [/catalog, /cart, /orders]
```

UI-слой в MVP не реализуется; поле фиксирует контракт для будущего
frontend-kit.

## 6. Примеры

### Customer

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
      group: customer-bff.realtime.<instance>
  replies: []
read_models:
  - id: catalog_list
    method: GET
    path: /customer/catalog
    source: GET /api/v1/catalog/products
  - id: order_by_id
    method: GET
    path: /customer/orders/{orderId}
    source: GET /api/v1/orders/{orderId}
ui:
  theme: customer
  modules: [catalog, cart, orders]
  routes: [/catalog, /cart, /orders]
```

### Seller

```yaml
name: seller
version: 0.1.0
role: seller
capabilities:
  - orders.order.read.own
  - orders.order.ship.own
kafka:
  produces:
    - topic: orders.commands.ship.v1
      type: orders.commands.ship
  subscribes: []
  replies: []
read_models:
  - id: seller_orders
    method: GET
    path: /seller/orders
    source: GET /api/v1/orders?sellerId={userId}
ui:
  theme: seller
  modules: [orders]
  routes: [/orders]
```

### Courier

```yaml
name: courier
version: 0.1.0
role: courier
capabilities:
  - delivery.delivery.read.own
  - delivery.delivery.complete.own
kafka:
  produces:
    - topic: delivery.commands.mark-delivered.v1
      type: delivery.commands.mark-delivered
  subscribes:
    - topic: delivery.events.delivery-assigned.v1
      type: delivery.events.delivery-assigned
      group: courier-bff.realtime.<instance>
  replies: []
read_models:
  - id: courier_deliveries
    method: GET
    path: /courier/deliveries
    source: GET /api/v1/deliveries?courierId={userId}
ui:
  theme: courier
  modules: [deliveries]
  routes: [/deliveries]
```

## 7. Текущее состояние

Все три манифеста заполнены по примерам §6:

- `clients/customer-bff/client-manifest.yaml`;
- `clients/seller-bff/client-manifest.yaml`;
- `clients/courier-bff/client-manifest.yaml`.

`bff-kit` загружает манифест при старте и проверяет, что все Kafka-топики
входят в канонический каталог.

## 8. Валидация

- JSON Schema — `manifest.schema.json`.
- CI: `scripts/check_contracts.py` валидирует каждый
  `clients/*/client-manifest.yaml` через `jsonschema` и сверяет топики
  с `contracts/topics.md`.
- `capabilities` сверяются с реестром capabilities (future).
- `kafka.*.topic` сверяются с `contracts/topics.md`.
