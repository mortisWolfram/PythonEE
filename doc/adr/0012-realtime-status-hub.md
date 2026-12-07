# ADR-0012: Realtime-статусы через in-memory OrderStatusHub

**Status:** Accepted — 2026-12-06
**Amends:** ADR-0009 (Realtime — SSE из BFF) — фиксирует fan-out и границы MVP
**Related:** ADR-0007 (статусная модель), ADR-0011 (JSON-контракты)

## Context

ADR-0009 выбрал SSE как транспорт для статуса заказа и внутренний HTTP
read API как источник snapshot'а. К Phase 6 в ядре уже публикуется
`orders.events.order-status-changed.v1` на каждый переход после создания
(`new → partially_shipped → shipped → delivered`), а customer BFF умеет
читать `GET /api/v1/orders/{orderId}/status` (см.
[`http.py`](../../core/src/modules/orders/presentation/http.py),
[`read_dto.py`](../../core/src/modules/orders/presentation/read_dto.py)).

Осталось решить, как доставлять события нескольким SSE-подписчикам
одного заказа в процессе BFF:

- без отдельной read-БД и материализованных проекций (ADR-0009);
- с авторитетным текущим состоянием при подключении и реконнекте;
- с изоляцией медленных клиентов, чтобы один SSE-поток не блокировал
  Kafka-консьюмер;
- с возможностью позже вынести fan-out в Redis без изменения HTTP/SSE
  контракта.

## Decision

### 1. In-memory hub в процессе BFF

Fan-out выполняет `OrderStatusHub`
([`hub.py`](../../clients/customer-bff/src/customer_bff/realtime/hub.py)) —
обычный объект в памяти процесса. Kafka-консьюмер вызывает `publish`,
hub раскладывает фрейм по очередям подписчиков. Никакой персистентности
и отдельного сервиса нет.

### 2. Ключ подписки — `(tenant, orderId)`

Ключ — `(tenant_id or "", order_id)`. `tenant_id` берётся из конверта
Kafka-события, а при подписке — из auth-заголовков identity BFF. Это
исключает доставку фрейма другому тенанту с тем же `orderId`. На один
ключ может быть несколько подписчиков (несколько вкладок/устройств).

### 3. Snapshot из core — авторитетный

Перед стартом SSE BFF читает `GET /api/v1/orders/{orderId}/status`
(то же делает ADR-0009) и отдаёт snapshot-фрейм. Snapshot содержит
`orderId`, `status`, `version`, `changedAt`. Он авторитетен: hub не
хранит состояние заказа, только live-подписчиков. Ошибки core до старта
потока возвращаются как JSON RFC 7807, а не как SSE.

### 4. Уникальная consumer group на инстанс

Манифест customer BFF объявляет группу
`customer-bff.realtime.<instance>`
([`client-manifest.yaml`](../../clients/customer-bff/client-manifest.yaml)).
`bff-kit.create_app`
([`app.py`](../../packages/bff-kit/src/bff_kit/app.py)) подставляет
`<instance>` (явный `instance_id` или `hostname-pid`) и создаёт
консьюмер на каждый `kafka.subscribes` binding. Уникальная группа
означает **broadcast**: каждый инстанс получает все события, а не
только свою долю партиций, и может обслуживать своих SSE-клиентов.

### 5. Lifecycle консьюмеров

Консьюмеры стартуют в lifespan приложения и останавливаются при
shutdown: `create_app` останавливает консьюмеры, дожидается их задач и
закрывает producer/core client. Если binding объявлен в манифесте, но handler не
подключён, BFF пишет warning и продолжает работу. `auto_offset_reset`
— `latest`, commit — после handler'а; Kafka-replay в MVP нет.

### 6. Дедупликация, backpressure, heartbeat

- `Last-Event-ID` = `version`. Если заголовка нет или
  `snapshot.version > Last-Event-ID`, BFF отправляет snapshot; иначе
  сразу переходит к live-фреймам.
- BFF хранит `sent = snapshot.version` и пропускает фреймы с
  `version <= sent` — защита от дублей и переупорядочивания после
  реконнекта.
- Очередь подписчика ограничена (по умолчанию 128). При переполнении
  hub удаляет медленного подписчика и кладёт close-sentinel: SSE
  закрывается, клиент переподключается и получает свежий snapshot.
  `publish` не блокирует Kafka-консьюмер.
- Heartbeat `: ping` каждые 15 секунд удерживает соединение через
  прокси и позволяет клиенту заметить обрыв.

### 7. В BFF нет persistent-проекции

BFF не хранит статусы заказов и не строит read-модель (ADR-0009).
Hub живёт только пока живы подписки; после рестарта состояние
восстанавливается из core. Это осознанно: меньше кода и нет второго
источника истины.

## Alternatives considered

| Вариант | Почему не выбран |
|---|---|
| WebSocket | Отклонён ADR-0009: для one-way статусов SSE проще, меньше инфраструктуры и нет двустороннего протокола |
| Redis pub/sub | Нужен для multi-instance fan-out, но в P0 один процесс BFF; добавляет зависимость и эксплуатацию. P1 — за тем же интерфейсом hub'а |
| Persistent projection в BFF | Отдельный ADR/read-БД: нужны upsert'ы, rebuild, retention, второй источник истины; оверкилл для MVP |
| Kafka replay для «догона» | Не нужен: snapshot `/status` авторитетен, а промежуточные переходы не требуются для отображения текущего статуса |
| Одна общая consumer group на все инстансы | Партиции делятся между инстансами, и клиент на инстансе без партиции не получает событие; broadcast-семантика ломается |
| Только polling | Не даёт realtime; используется лишь как fallback |

## Consequences

**P0 (принято в MVP):**

+ Нет новой инфраструктуры: hub — часть процесса BFF.
+ Snapshot из core авторитетен; BFF не хранит состояние и не расходится
  с ядром.
+ Bounded queue изолирует медленных клиентов от Kafka-консьюмера.
+ Уникальная группа на инстанс даёт простой broadcast без partition
  assignment.
- Один процесс/инстанс: hub не разделяется между процессами.
- События не реплеятся; при рестарте/обрыве пропущенные переходы не
  доигрываются, но текущий статус восстанавливается snapshot'ом.
- `changedAt` для `partially_shipped` приблизителен: `read_dto._changed_at`
  использует `shipped_at` (NULL при частичной отгрузке) → `created_at`.
- Каждый инстанс создаёт отдельную consumer group; при большом числе
  реплик это увеличивает нагрузку на Kafka (приемлемо для MVP).

**P1 (после MVP):**

- Redis pub/sub для multi-instance fan-out и SSE-failover.
- `orders.status_changed_at` (миграция 0006) — точное время последнего
  перехода вместо эвристики.
- `fetch-event-source` на клиенте, если нужны кастомные заголовки
  поверх SSE.
- Метрики: активные SSE-соединения, overflow подписчиков, consumer lag.
- E2E полного §5, включая SSE и fallback polling.

## Related

- ADR-0007 (статусная модель и `order-status-changed`)
- ADR-0009 (BFF ↔ core, SSE)
- ADR-0011 (JSON-контракты)
- `doc/architecture.md` §7–§8, §12
- [`orders.py`](../../clients/customer-bff/src/customer_bff/orders.py)
- [`hub.py`](../../clients/customer-bff/src/customer_bff/realtime/hub.py)
- [`consumer.py`](../../clients/customer-bff/src/customer_bff/realtime/consumer.py)
- [`app.py`](../../packages/bff-kit/src/bff_kit/app.py)
- [`kafka.py`](../../packages/bff-kit/src/bff_kit/kafka.py)
- [`client-manifest.yaml`](../../clients/customer-bff/client-manifest.yaml)
- `doc/contracts/events/orders.events.order-status-changed.v1.schema.json`
- `doc/contracts/bff-openapi.yaml`
