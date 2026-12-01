# ADR-0006: Границы агрегата Order

**Status:** Accepted — 2026-11-22
**Amended:** 2026-11-27 (статусная модель и доставка — ADR-0007/ADR-0008)

## Context

Модуль `orders` — единственный в ядре, где есть настоящее поведение в этой итерации:
создание заказа и отгрузка. Нужно определить границы транзакционного согласования
(aggregate boundary), чтобы инварианты проверялись в одном месте, а конкурентные
изменения не оставляли заказ в противоречивом состоянии.

Ключевые вопросы:

- `OrderItem` — часть `Order` или отдельный агрегат?
- Что значит «отгрузить заказ», если в нём товары нескольких продавцов?
- Где проверять права: в домене или в application-слое?

## Decision

### 1. `Order` — единственный aggregate root. `OrderItem` — сущность внутри агрегата

`OrderItem` не имеет собственного жизненного цикла вне заказа. Его идентичность
определяется парой `(order_id, product_id)` — вне заказа не существует.
Все переходы (`ship`) применяются к `Order`, а `OrderItem` меняется только через
поведение корня (`Order.ship(seller_id)` → `item.mark_shipped()`).

**Следствие:** репозиторий загружает/сохраняет `Order` вместе с items одной
транзакцией. `OrderRepository` не имеет методов `get_item` / `add_item` —
это нарушило бы границу.

### 2. Отгрузка per-seller

Заказ может содержать товары нескольких продавцов. Каждый `ship(seller_id)`
отгружает **только items этого продавца** и эмитит `OrderShipped` с:

- `sellerId` — кто отгрузил,
- `shippedItemIds` — какие позиции.

Статус `Order`:

- `NEW` (в коде пока `CREATED`) — ни одна позиция не отгружена,
- `PARTIALLY_SHIPPED` — хотя бы одна отгружена, но не все,
- `SHIPPED` — все items отгружены,
- `DELIVERED` — доставка завершена (добавлено ADR-0007).

`sellerId` хранится **на `OrderItem`**, не на `Order`. Заказ может содержать
товары разных продавцов, поэтому «seller заказа» не определён.

### 3. Инварианты (все в `Order` / `OrderItem` / value objects)

- **Пустой заказ запрещён:** `Order.create(items=[])` → `EmptyOrderError`.
- **Количество > 0:** `OrderItem(quantity <= 0)` → `InvalidOrderItemError`.
- **Цена >= 0 и валюта ISO-4217:** `Money(amount < 0)` / невалидная валюта → `InvalidOrderItemError`.
- **Ship только из `NEW` или `PARTIALLY_SHIPPED`:** повторный `ship` того же
  seller'а → `CannotShipOrderError`.
- **Ship только своего seller'а:** `seller_id ∉ order.sellers()` → `AccessDeniedError`.
- **`shipped_at`** выставляется только когда `status == SHIPPED`.
- **`delivered_at`** выставляется только когда `status == DELIVERED`.

### 4. Проверка прав — в домене, не в handler'е

`AccessDeniedError` бросается из `Order.ship(seller_id)` — это **доменное
правило**, а не application-level проверка. Handler (`ShipOrderHandler`)
просто вызывает `order.ship(...)`; если продавец не участник заказа, домен
сам откажет. Это соответствует DDD: инвариант «только участник может
отгрузить свою часть» неотделим от агрегата.

### 5. Границы MVP

- В MVP демо-заказы создаются с одним продавцом, поэтому UI-переход
  `new → shipped` выглядит прямым. Домен при этом остаётся per-seller.
- `delivered` ставится **не seller'ом**, а модулем `delivery` после события
  `delivery.events.delivery-completed.v1`. `Order` не вызывает delivery напрямую.
- История статусов и отдельная read-модель — ADR-0007 / `doc/architecture.md`.

## Alternatives considered

| Альтернатива | Почему нет |
|---|---|
| `OrderItem` как отдельный агрегат | Нужен сага-паттерн для консистентности `Order` + items. Оверкилл для маркетплейса, где заказ — явная транзакционная единица. |
| `ship()` переводит весь заказ в `SHIPPED` после первого seller'а | Семантически неверно: заказ ещё не весь отгружен. Ломает модель для клиентов (покупатель видит «shipped», но часть товаров не пришла). |
| `sellerId` на `Order` (один продавец на заказ) | Противоречит реальности маркетплейса и DTO §5 (`sellerId` на item). |
| Права проверять в `ShipOrderHandler` до `order.ship()` | Дублирование логики: домен всё равно должен защищать инвариант (иначе можно обойти через прямой вызов `order.ship()`). |

## Consequences

**Положительно:**

- Один агрегат — одна транзакция. `UnitOfWork` закрывает `orders` + `outbox`
  одной транзакцией; атомарность «изменение + событие» гарантирована.
- Инварианты в одном месте; тесты на домен покрывают все переходы.
- Per-seller ship открывает путь к маркетплейной модели без переработки.

**Отрицательно:**

- `Order` загружает **все** items даже когда нужен только один seller —
  для больших заказов (100+ позиций) это overhead. Mitigation: индекс
  `ix_order_items_seller_id`, `selectinload` для items. При росте — вынести
  `ship` в отдельный агрегат с сагой (это будет ADR-000X).
- `PARTIALLY_SHIPPED` добавляет третье состояние — read-модели должны
  его учитывать (в MVP read path появится в Phase 2–6, см. `doc/architecture.md`).
- `update()` в репозитории синхронизирует только флаг `shipped` по `product_id` —
  если в будущем появятся другие мутации items (`change_quantity`), нужен
  полноценный diff. Сейчас — `TODO` в `repository.py`.

## Related

- `doc/architecture.md` §5, §7
- ADR-0004 (aiokafka), ADR-0005 (DI)
- ADR-0007 (статусная модель)
- ADR-0008 (доставка)
- `core/src/modules/orders/domain/entities.py`
- `core/src/modules/orders/application/outbox.py`
