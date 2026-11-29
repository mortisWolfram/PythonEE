# ADR-0007: Статусная модель заказа

**Status:** Accepted — 2026-11-27
**Supersedes:** часть ADR-0006 в части перечня статусов (границы агрегата не меняются)

## Context

Контракт MVP (`doc/mvp-scope.md`) говорит: продавец меняет статус
`new → shipped`, курьер отмечает `delivered`. В коде сейчас есть
`CREATED`, `PARTIALLY_SHIPPED`, `SHIPPED`; статуса `DELIVERED` нет.
При этом `Order.ship()` реализован per-seller: заказ из товаров нескольких
продавцов может стать `PARTIALLY_SHIPPED`.

Нужно зафиксировать единый словарь статусов для API, событий, БД и тестов,
чтобы BFF, read path и realtime не расходились.

## Decision

### 1. Канонические статусы (wire/API/БД)

| Статус | Значение | Кто переводит |
|---|---|---|
| `new` | Заказ создан, ни одна позиция не отгружена | `orders` при создании |
| `partially_shipped` | Часть позиций отгружена, часть нет | `orders` при `ship` seller'а |
| `shipped` | Все позиции отгружены | `orders` при последнем `ship` |
| `delivered` | Доставка завершена | `orders` по событию `delivery.events.delivery-completed.v1` |

`cancelled` в MVP **не входит** (см. out of scope). Статус `delivered` —
терминальный.

### 2. Переходы

```
new ──ship (часть позиций)──▶ partially_shipped
new ──ship (все позиции)────▶ shipped
partially_shipped ──ship (последняя позиция)──▶ shipped
shipped ──delivery-completed──▶ delivered
```

Запрещено:

- `new`/`partially_shipped` → `delivered` (курьер не может доставить неотгруженное);
- любой переход из `delivered`;
- повторный `ship` того же seller'а (домен: `CannotShipOrderError`).

### 3. Соответствие коду

- Внутренний `OrderStatus.CREATED` **мапится** в `new` на границе API/событий.
  В Phase 2–6 код можно переименовать в `NEW`, но wire-контракт уже фиксирован.
- Добавляется `OrderStatus.DELIVERED = "delivered"` и поле `delivered_at`.
- `PARTIALLY_SHIPPED` остаётся, даже если MVP-демо использует одного продавца.

### 4. События

- `orders.events.order-placed.v1` — факт создания (существующее).
  Создание — это начальное состояние `new`, отдельный
  `order-status-changed` для него не публикуется.
- `orders.events.order-shipped.v1` — факт отгрузки seller'ом (существующее).
- `orders.events.order-status-changed.v1` — **новое** интеграционное событие
  на **каждый переход после создания** (`new → partially_shipped`,
  `→ shipped`, `→ delivered`). Используется realtime и read-моделями.
  Payload: `orderId`, `fromStatus`, `toStatus`, `changedAt`, `changedBy`
  (`role`, `id`), `reason`, `version`.
- `delivery.events.delivery-completed.v1` — вход для перехода в `delivered`
  (см. ADR-0008).

`order-placed`/`order-shipped` не заменяются на `order-status-changed`:
первые — доменные факты, второе — унифицированный поток для UI/read path.

### 5. Видимость статуса

- Покупатель видит полный статус заказа.
- Продавец видит статус заказа и **только свои** позиции; при
  `partially_shipped` он видит, что его часть отгружена.
- Курьер видит статус `shipped`/`delivered` и данные доставки.

### 6. Оптимистическая блокировка

Для MVP достаточно `version` (integer) в `orders` и проверки при `update`.
Если два seller'а одновременно ship'ят один заказ, второй получает
конфликт и повторяет операцию. Детали реализации — Phase 4–5.

## Alternatives considered

| Вариант | Почему нет |
|---|---|
| Только `new → shipped`, без `partially_shipped` | Ломает per-seller модель и вводит в заблуждение покупателя при мультипродавцовом заказе |
| Отдельный статус доставки только в `delivery`, не в `orders` | Покупатель и read path должны видеть единый статус заказа; иначе два источника истины |
| `delivered` ставит seller | Seller не управляет доставкой; это роль курьера/модуля delivery |
| Отдельные статусы `picked_up`, `in_transit` в заказе | Это детали доставки; в MVP они остаются в `Delivery`, наружу отдаётся `delivered` |

## Consequences

+ Единый словарь для API, событий, БД, тестов
+ Realtime и read path подписываются на один поток `order-status-changed`
+ Per-seller семантика сохранена, MVP-демо остаётся простым
- Появляется дополнительное событие и требование к версионированию
- `partially_shipped` усложняет UI покупателя (нужно объяснять частичную отгрузку)
- Требуется миграция: `delivered_at`, `version`, `DELIVERED` в enum/БД

## Related

- `doc/mvp-scope.md` §Статусы
- ADR-0006 (границы агрегата)
- ADR-0008 (доставка)
- `doc/contracts/events/orders.events.order-status-changed.v1.schema.json`
- `core/src/modules/orders/domain/value_objects.py`
