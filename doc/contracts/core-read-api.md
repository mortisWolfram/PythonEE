# Core read API (internal)

Внутренний read-only HTTP API ядра. Используется только BFF в приватной
сети; наружу не публикуется. Публичный контракт — `bff-openapi.yaml`.

**Принципы:**

- Только `GET`; изменяющие операции — через Kafka.
- Аутентификация — доверенные заголовки от BFF (MVP).
- Ядро проверяет владение и возвращает 403/404 при нарушении.
- Ошибки — RFC 7807 (`application/problem+json`).
- Пагинация — `page` (1-based), `pageSize` (default 20, max 100).

## 1. Заголовки

| Заголовок | Обязателен | Описание |
|---|---|---|
| `X-User-Id` | да | UUID текущего пользователя |
| `X-User-Role` | да | `customer` / `seller` / `courier` |
| `X-Tenant-Id` | нет | tenant |
| `X-Request-Id` | нет | трассировка; ядро генерирует при отсутствии |

## 2. Эндпоинты

### 2.1. `GET /api/v1/catalog/products`

Список товаров.

Query:

| Параметр | Тип | Обяз. | Описание |
|---|---|---|---|
| `page` | int ≥ 1 | нет | default 1 |
| `pageSize` | int 1..100 | нет | default 20 |
| `sellerId` | uuid | нет | фильтр по продавцу |
| `q` | string | нет | поиск по имени |

Ответ `200`:

```json
{
  "items": [
    {
      "productId": "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f",
      "sellerId": "5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f",
      "name": "Widget",
      "price": { "amount": "100.00", "currency": "RUB" },
      "availableQuantity": 10
    }
  ],
  "page": 1,
  "pageSize": 20,
  "total": 1
}
```

### 2.2. `GET /api/v1/catalog/products/{productId}`

Ответ `200` — `CatalogItem`; `404` — товар не найден.

### 2.3. `GET /api/v1/orders/{orderId}`

Заказ с проверкой видимости:

- `customer`: `order.customerId == X-User-Id`;
- `seller`: в заказе есть позиции `sellerId == X-User-Id`; возвращаются
  только эти позиции, **без** `deliveryAddress`, `recipient`, `customerId`
  и общей суммы заказа;
- `courier`: доступ только через delivery-эндпоинт; прямой доступ к
  заказу — `403` (MVP).

Ответ `200` — `Order`:

```json
{
  "orderId": "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f",
  "customerId": "3f3f3f3f-3f3f-4f3f-8f3f-3f3f3f3f3f3f",
  "status": "new",
  "items": [
    {
      "productId": "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f",
      "sellerId": "5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f",
      "name": "Widget",
      "quantity": 2,
      "unitPrice": { "amount": "100.00", "currency": "RUB" },
      "shipped": false
    }
  ],
  "totalAmount": { "amount": "200.00", "currency": "RUB" },
  "deliveryAddress": {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000"
  },
  "recipient": { "name": "Иван Иванов", "phone": "+79990000000" },
  "createdAt": "2026-11-27T10:00:00Z",
  "shippedAt": null,
  "deliveredAt": null,
  "version": 1
}
```

Для `seller` форма ответа — `SellerOrder` (см. `bff-openapi.yaml`):
`orderId`, `status`, `items` только этого продавца, `createdAt`,
`shippedAt`, `deliveredAt`, `version`. Полей `customerId`,
`deliveryAddress`, `recipient`, `totalAmount` в ответе нет.

### 2.4. `GET /api/v1/orders`

Список заказов.

Query:

| Параметр | Тип | Обяз. | Описание |
|---|---|---|---|
| `customerId` | uuid | нет | для customer; должен совпадать с `X-User-Id` |
| `sellerId` | uuid | нет | для seller; должен совпадать с `X-User-Id` |
| `status` | enum | нет | `new` / `partially_shipped` / `shipped` / `delivered` |
| `page` | int | нет | default 1 |
| `pageSize` | int | нет | default 20, max 100 |

Ответ `200` — `OrderPage` `{items, page, pageSize, total}`.
Для seller в `items` только его позиции и только его поля
(`SellerOrder` в публичном OpenAPI); PII покупателя не возвращается.

### 2.5. `GET /api/v1/orders/{orderId}/status`

Лёгкий snapshot для SSE-подключения.

Ответ `200`:

```json
{
  "orderId": "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f",
  "status": "shipped",
  "version": 3,
  "changedAt": "2026-11-27T10:05:00Z"
}
```

### 2.6. `GET /api/v1/deliveries/{deliveryId}`

Ответ `200` — `Delivery`; `403`, если `courierId != X-User-Id`.

```json
{
  "deliveryId": "7f7f7f7f-7f7f-4f7f-8f7f-7f7f7f7f7f7f",
  "orderId": "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f",
  "courierId": "8f8f8f8f-8f8f-4f8f-8f8f-8f8f8f8f8f8f",
  "status": "assigned",
  "address": {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000"
  },
  "recipient": { "name": "Иван Иванов", "phone": "+79990000000" },
  "orderSummary": {
    "itemsCount": 1,
    "items": [
      { "productId": "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f", "name": "Widget", "quantity": 2 }
    ]
  },
  "assignedAt": "2026-11-27T10:06:00Z",
  "deliveredAt": null,
  "version": 1
}
```

Курьер **не видит цены** — только состав и количество.

### 2.7. `GET /api/v1/deliveries`

Query:

| Параметр | Тип | Обяз. | Описание |
|---|---|---|---|
| `courierId` | uuid | нет | должен совпадать с `X-User-Id` для courier |
| `status` | enum | нет | `pending_assignment` / `assigned` / `picked_up` / `delivered` / `failed` |
| `page` | int | нет | default 1 |
| `pageSize` | int | нет | default 20, max 100 |

Ответ `200` — `DeliveryPage` `{items, page, pageSize, total}`.

## 3. Видимость (сводка)

| Роль | Каталог | Заказы | Доставки |
|---|---|---|---|
| customer | read | только свои, полностью | нет |
| seller | read | только заказы со своими позициями; только свои позиции, без адреса/телефона/суммы заказа | нет |
| courier | read | нет (только через delivery) | только свои |

## 4. Ошибки

RFC 7807:

```json
{
  "type": "https://python-ee.local/problems/forbidden",
  "title": "Forbidden",
  "status": 403,
  "detail": "order does not belong to the current customer",
  "instance": "/api/v1/orders/6f6f...",
  "traceId": "9f9f9f9f-9f9f-4f9f-8f9f-9f9f9f9f9f9f"
}
```

| Код | Когда |
|---|---|
| 400 | неверные query-параметры |
| 401 | нет/невалидны заголовки идентичности |
| 403 | нет доступа к ресурсу |
| 404 | ресурс не найден |
| 422 | семантическая ошибка фильтра |
| 503 | БД недоступна |

## 5. Ограничения MVP

- Нет кэша; каждый запрос — SQL.
- Нет отдельной read-БД/проекций; читаем нормализованные таблицы.
- Нет `ETag`/`If-None-Match`.
- Нет сортировки (кроме дефолтной `createdAt desc` для списков).
- Нет полнотекстового поиска; `q` — `ILIKE` по имени.
