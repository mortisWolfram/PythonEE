# ADR-0008: Назначение курьера и модель Delivery

**Status:** Accepted — 2026-11-27

## Context

MVP требует: «Курьер видит назначенный заказ и отмечает доставку».
Сейчас модуль `delivery` пуст, в `Order` нет `courier_id`, нет адреса
доставки, нет статуса `delivered`. Не определено, кто и когда назначает
курьера. Админ-панель и ручной диспетчер в MVP out of scope.

## Decision

### 1. Модель

Новый bounded context `delivery` с агрегатом `Delivery` (одна активная
доставка на заказ в MVP):

| Поле | Тип | Примечание |
|---|---|---|
| `deliveryId` | UUID | PK |
| `orderId` | UUID | unique, FK-ссылка логическая (без cross-module FK) |
| `courierId` | UUID \| null | назначенный курьер |
| `status` | enum | `pending_assignment`, `assigned`, `picked_up`, `delivered`, `failed` |
| `address` | snapshot | копия адреса из заказа |
| `recipient` | snapshot | имя + телефон |
| `createdAt` | datetime | |
| `assignedAt` | datetime \| null | |
| `pickedUpAt` | datetime \| null | опционально в MVP |
| `deliveredAt` | datetime \| null | |
| `version` | int | оптимистическая блокировка |

`failed` зарезервирован, но в MVP не используется (нет сценария отказа).

### 2. Когда создаётся доставка

`delivery` подписан на `orders.events.order-shipped.v1`. Событие содержит
`orderStatus` (`partially_shipped` | `shipped`). Когда приходит
`orderStatus = shipped`, модуль создаёт `Delivery` в статусе
`pending_assignment` и пытается назначить курьера. На
`partially_shipped` доставка не создаётся.

До этого модуль `delivery` хранит проекцию
`order_delivery_snapshots` (`orderId` PK, адрес, получатель, состав
заказа) из `orders.events.order-placed.v1`. При создании `Delivery`
данные копируются в `deliveries`; проекция не является источником истины
для заказа. Модуль не читает чужую БД и не делает синхронный вызов в
`orders`. После `delivered` проекция может быть архивирована/удалена по
retention-политике.

Порядок между разными топиками Kafka не гарантирован, даже при одном
ключе. Если `order-shipped` со `orderStatus = shipped` пришёл раньше
`order-placed`, `delivery` сохраняет `pending_order_ship` и завершает
создание доставки, когда появится проекция. При таймауте — retry, затем
DLQ.

> MVP-упрощение: одна доставка на заказ. Частичные отгрузки не порождают
> отдельные доставки; доставка создаётся только при полном `shipped`.

### 3. Кто назначает

**Автоматически, модуль `delivery`.** Стратегия `CourierAssigner`:

- MVP: выбрать активного курьера с наименьшим числом активных доставок
  (`assigned` + `picked_up`); tie-break по `courierId`.
- Если курьеров нет — оставить `pending_assignment` и повторять попытку
  по таймеру (например, раз в 30 секунд) и при событии появления курьера
  (future `identity.events.courier-available.v1`).
- Ручное назначение — future admin/dispatcher. Повторная попытка в MVP —
  внутренний вызов application-сервиса `AssignCourier` (не Kafka-топик):
  его дёргает таймер или тест.

Курьер — пользователь `identity` с ролью `courier`. `courierId` приходит
из auth-заголовка BFF (см. ADR-0009).

Список доступных курьеров `delivery` получает через read-only
application-порт `CourierDirectory` (реализация — `identity`), а число
активных доставок считает по собственной таблице `deliveries`. Прямой
доступ к таблицам `identity` запрещён.

### 4. Команды и события

| Тип | Имя | Кто | Когда |
|---|---|---|---|
| command | `delivery.commands.mark-delivered.v1` | courier-bff | курьер отмечает доставку |
| event | `delivery.events.delivery-assigned.v1` | core.delivery | курьер назначен |
| event | `delivery.events.delivery-completed.v1` | core.delivery | доставка завершена |

`mark-delivered`:

- валидирует `delivery.courierId == actor.courierId`;
- разрешён только из `assigned` или `picked_up`;
- идемпотентен по `messageId`;
- выставляет `deliveredAt` на сервере (не доверяет клиентскому времени);
- публикует `delivery-completed`.

### 5. Завершение заказа

`orders` подписан на `delivery.events.delivery-completed.v1`:

- проверяет, что заказ в `shipped`;
- переводит в `delivered`, ставит `delivered_at`;
- публикует `orders.events.order-status-changed.v1`.

`delivery` **не пишет** в таблицу `orders` напрямую.

### 6. Read path курьера

`GET /courier/deliveries?status=assigned` читает из core read API
(`deliveries` join order summary). Курьер видит только свои доставки:
`courierId` берётся из auth-заголовка, не из query.

## Alternatives considered

| Вариант | Почему нет |
|---|---|
| Назначать курьера при создании заказа | Заказ ещё не отгружен; курьер простаивал бы |
| Одна доставка на каждую позицию/продавца | Усложняет MVP, несколько курьеров на один заказ |
| Ручное назначение через админку | Админ-панель out of scope |
| Синхронный вызов `orders` из `delivery` | Нарушает границы модулей и Kafka-backbone |
| `delivered` ставит seller/orders напрямую | Нет владельца факта доставки; нужен аудит курьера |

## Consequences

+ Чёткий владелец жизненного цикла доставки
+ Автоназначение без админки
+ Адрес/получатель не текут в широкие события без необходимости
  (проекция в delivery)
- Появляется eventual consistency: `shipped` → `delivery` создаётся асинхронно
- Нужен таймер/retry при отсутствии курьеров
- Одна доставка на заказ — упрощение, которое придётся пересмотреть
  при раздельных отгрузках
- PII (адрес, телефон) хранится в `delivery` и в проекции; нужна политика retention

## Related

- ADR-0007 (статусная модель)
- ADR-0009 (BFF ↔ core)
- ADR-0010 (адрес доставки)
- `doc/contracts/events/delivery.*.schema.json`
- `doc/contracts/topics.md`
