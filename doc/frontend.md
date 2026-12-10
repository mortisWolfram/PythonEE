# Паспорт фронтенда PythonEE

> Документ для загрузки в агента-разработчика.
>
> **Версия:** 1.4 · **Дата:** 2026-12-10 · **Статус:** Active (as-built)
> **Ветка:** `Front` · **Репозиторий:** https://github.com/mortisWolfram/PythonEE
>
> **Changelog:**
> - **1.4** — F3: `courier-app` (каркас, `DeliveriesPage` с фильтром статуса в URL,
>   `DeliveryPage` с delivered). Условия `canMarkDelivered`/`isDeliverySettled`/polling
>   вынесены в `lib/delivery.ts` и покрыты тестами; зафиксировано as-built поведение
>   `POST /delivered` (идемпотентный `202` для `delivered`, реальный `409` для
>   `pending_assignment`/`failed`). Чек-лист приёмки F3 — §14.7.
> - **1.3** — F2: `seller-app` (каркас, `OrdersPage` с фильтром статуса в URL,
>   `OrderPage` с ship). Условие остановки polling вынесено в `nextPollIntervalMs`
>   и покрыто тестами; зафиксировано as-built поведение повторной отгрузки (BFF → `202`,
>   доменная ошибка в DLQ, состояние не меняется). Чек-лист приёмки F2 — §14.6.
> - **1.2** — F0 закрыт, F1 (customer) реализован и проверен сквозным сценарием:
>   корзина, checkout, список заказов, карточка заказа + SSE (`new → shipped → delivered`).
>   Добавлен `GET /customer/orders` в customer-bff; identity-зависимый кэш запросов;
>   уточнены правила корзины (валидация входа, нормализация количества) и polling на 4xx.
>   SSE открывается только после успешного snapshot (защита от ложного `404` сразу после
>   checkout); пополнение регрессионных тестов до 83.
> - **1.1** — as-built после Phase 6–7: BFF read/SSE, seller, courier, delivery и compose
>   реализованы; актуализированы блокеры, состояние кода и план F0–F5.
> - **1.0** — исходный паспорт фронтенда.

---

## Содержание

1. [Контекст проекта](#1-контекст-проекта)
2. [Источники истины](#2-источники-истины)
3. [Бэкенд — факты](#3-бэкенд--факты)
4. [Доменная модель](#4-доменная-модель)
5. [HTTP-контракт BFF](#5-http-контракт-bff)
6. [Фронтенд — архитектура](#6-фронтенд--архитектура)
7. [frontend-kit — контракт](#7-frontend-kit--контракт)
8. [Приложения](#8-приложения)
9. [Соглашения и правила](#9-соглашения-и-правила)
10. [Текущее состояние](#10-текущее-состояние)
11. [Блокеры и риски](#11-блокеры-и-риски)
12. [План реализации](#12-план-реализации)
13. [Требования к качеству](#13-требования-к-качеству)
14. [Чек-лист приёмки](#14-чек-лист-приёмки-f0)
15. [Ссылки](#15-ссылки)
16. [Данные и кэш](#16-данные-и-кэш)
17. [Окружения и деплой](#17-окружения-и-деплой)
18. [Тест-план](#18-тест-план)
19. [Definition of Done фронта](#19-definition-of-done-фронта)

---

## 1. Контекст проекта

Маркетплейс PythonEE. Бэкенд — модульный монолит на FastAPI + Kafka + Postgres; три BFF (`customer`, `seller`, `courier`). Задача фронтенда — три SPA, закрывающие сквозной сценарий:

1. Покупатель видит каталог → кладёт товар в корзину → оформляет заказ.
2. Продавец видит заказ и отгружает свои позиции.
3. Курьер видит назначенную доставку и отмечает `delivered`.
4. Покупатель видит статус заказа в реальном времени (SSE).

**Стек фронта:** React 18 + Vite + TypeScript (strict) + TanStack Query v5 + React Router 6 + Tailwind CSS v4 + Vitest + Playwright + openapi-typescript.

**Write path:** Kafka-команды, ответ `202 Accepted`.
**Read path:** внутренний read API ядра, BFF проксирует.
**Realtime:** SSE из customer-bff (источник — Kafka).

---

## 2. Источники истины

В порядке приоритета:

1. **`doc/contracts/bff-openapi.yaml`** — публичный HTTP-контракт BFF. Единственный источник типов и путей.
2. **`doc/mvp-scope.md`** — объём MVP, роли, статусы, acceptance criteria, ограничения.
3. **`doc/architecture.md`** — архитектура бэкенда (Kafka, read path, SSE, auth-stub, DLQ).
4. **`doc/frontend.md`** (этот документ) — правила фронта, структура, стек, DoD.
5. **Код бэкенда** (`clients/*`, `core/src/shared/demo/seed.py`) — факты о реализованном.

**Историческая справка:** `doc/docsfrontend-prompt.md` — ранняя пошаговая инструкция. Она
не является нормативной: в ней упоминаются нативный `EventSource` и CSS Modules, что
противоречит принятым решениям (auth-заголовки требуют `@microsoft/fetch-event-source`,
UI — Tailwind). Использовать только как источник идей.

**Правило разрешения конфликтов:** при расхождении OpenAPI и фактического кода BFF —
**OpenAPI главный** для фронта. Расхождение фиксируется как риск, фронт пишется против
контракта. Если контракт противоречит сам себе — приоритет у `doc/mvp-scope.md` §2 (in scope).

---

## 3. Бэкенд — факты

### 3.1. Адреса

| Сервис | Адрес | Назначение |
|---|---|---|
| core | `http://localhost:8000` | Ядро (read API + Kafka consumers) |
| customer-bff | `http://localhost:8001` | Покупатель |
| seller-bff | `http://localhost:8002` | Продавец |
| courier-bff | `http://localhost:8003` | Курьер |
| Kafka UI | `http://localhost:8090` | Отладка |
| Postgres | `localhost:5432` | Состояние ядра |

Gateway `:8080` — прод-схема, **в dev не используется**. Dev — Vite proxy напрямую на `8001`/`8002`/`8003`.

### 3.2. Seed-данные (`core/src/shared/demo/seed.py`)

| Сущность | ID | Дополнительно |
|---|---|---|
| Seller | `11111111-1111-4111-8111-111111111111` | role `seller`, email `seller@example.com` |
| Customer | `22222222-2222-4222-8222-222222222222` | role `customer`, email `customer@example.com` |
| Courier | `33333333-3333-4333-8333-333333333333` | role `courier`, email `courier@example.com` |
| Product 1 | `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01` | `Widget`, 100.00 RUB, qty 10 |
| Product 2 | `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa02` | `Gadget`, 250.50 RUB, qty 5 |
| Product 3 | `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03` | `Doohickey`, 49.99 RUB, qty 7 |

`tenantId` в seed не задаётся; `X-Tenant-Id` опционален. `tenant-1` — произвольный dev-дефолт фронта.

### 3.3. Auth-stub

BFF доверяет заголовкам (без логина/регистрации/JWT):

| Заголовок | Обязателен | Пример | Назначение |
|---|---|---|---|
| `X-User-Id` | да | UUID | Идентичность |
| `X-User-Role` | да | `customer` / `seller` / `courier` | Роль |
| `X-Tenant-Id` | нет | `tenant-1` | Tenant |
| `X-Request-Id` | нет | UUID | Трассировка |

Фронт хранит identity в `localStorage` под ключом `python-ee.identity`. `DevAuthBar` позволяет менять `userId`/`role`/`tenantId` в dev.

### 3.4. Статус BFF (as-built на 2026-12-09)

| Компонент | Статус | Что реализовано |
|---|---|---|
| `customer-bff` catalog | ✅ Работает | `GET /customer/catalog`, `GET /customer/catalog/{id}` |
| `customer-bff` checkout | ✅ Работает | `POST /customer/orders` |
| `customer-bff` read/SSE | ✅ Работает | `GET /customer/orders`, `/{id}`, `/{id}/stream` (snapshot + live, heartbeat 15 с) |
| `seller-bff` | ✅ Работает | `GET /seller/orders`, `/{id}`, `POST /{id}/ship` |
| `courier-bff` | ✅ Работает | `GET /courier/deliveries`, `/{id}`, `POST /{id}/delivered` |
| `core.delivery` | ✅ Реализован | Проекция доставки, автоназначение курьера, `assigned → delivered` |
| `core` read API | ✅ Работает | `/api/v1/catalog/products`, `/api/v1/orders`, `/{id}/status` |

**Docker Compose:** собирается и поднимается healthy; seed + demo-сценарий проходят.
Ограничение: `core/.pytest_cache` и другие кэши исключены через `**/...` в `.dockerignore`.

**Frontend (as-built на 2026-12-09):** `packages/frontend-kit` и `frontends/customer-app`
собираются, гейты `lint`/`typecheck`/`test`/`build` зелёные. F1 (customer) реализован:
каталог → товар → корзина → checkout → список заказов → карточка заказа с SSE.
`frontends/seller-app` и `frontends/courier-app` появятся в F2/F3. Подробности — §10.1.

---

## 4. Доменная модель

### 4.1. Статусы заказа

Последовательность: **`new` → `partially_shipped` → `shipped` → `delivered`**

| Статус | Значение |
|---|---|
| `new` | Создан, ничего не отгружено |
| `partially_shipped` | Часть позиций отгружена (multi-seller) |
| `shipped` | Все позиции отгружены |
| `delivered` | Доставка завершена |

**Фронт использует только эти строки.** В коде ядра может встречаться `CREATED`; на границе API уже мапится в `new` (подтверждено `OrderAccepted.status: "new"` в OpenAPI).

### 4.2. Статусы доставки

Последовательность: **`pending_assignment` → `assigned` → `picked_up` → `delivered`** (или `failed`).

`pending_assignment` — доставка создана, курьер ещё не назначен; в текущем MVP
sweeper назначает курьера автоматически (интервал по умолчанию 30 с). UI должен
показывать это состояние, но не давать кнопку «Доставлено». Основные состояния
для сценария: `assigned` и `delivered`.

### 4.3. Видимость данных по ролям

| Роль | Что видит | Что скрыто |
|---|---|---|
| **Customer** | Свой заказ целиком (позиции, адрес, сумма, статус), каталог | — |
| **Seller** | Заказ с **только своими позициями**, статус | `customerId`, адрес, телефон, `totalAmount` |
| **Courier** | Свою доставку, адрес/получатель, состав заказа **без цен** | цены, `customerId`, `totalAmount` |

Типы `SellerOrder` и `Delivery` в OpenAPI уже отражают урезанную видимость; фронт **не пытается** запросить скрытые поля.

### 4.4. Money — строка

- Форма: `{ amount: string, currency: string }`.
- `amount` — строка вида `"100.00"`.
- **Итог корзины считается в копейках (integer), не во `float`** — иначе артефакты округления. Вывод — `"X.YY"`.
- `currency` — ISO 4217 (`RUB` в seed).

---

## 5. HTTP-контракт BFF

Полный контракт — `doc/contracts/bff-openapi.yaml`. Ниже — сводка.

### 5.1. Customer (`/customer/*`)

| Метод | Путь | Параметры / тело | Ответ |
|---|---|---|---|
| GET | `/customer/catalog` | `page`, `pageSize`, `sellerId?`, `q?` | `CatalogPage` |
| GET | `/customer/catalog/{productId}` | — | `CatalogItem` |
| POST | `/customer/orders` | `Idempotency-Key` + `CreateOrderRequest` | `202 OrderAccepted` |
| GET | `/customer/orders` | `page`, `pageSize`, `status?` | `OrderPage` |
| GET | `/customer/orders/{orderId}` | — | `Order` |
| GET | `/customer/orders/{orderId}/stream` | `Last-Event-ID?` | `text/event-stream` |

### 5.2. Seller (`/seller/*`)

| Метод | Путь | Параметры / тело | Ответ |
|---|---|---|---|
| GET | `/seller/orders` | `page`, `pageSize`, `status?` | `SellerOrderPage` |
| GET | `/seller/orders/{orderId}` | — | `SellerOrder` |
| POST | `/seller/orders/{orderId}/ship` | `Idempotency-Key` | `202 ShipAccepted` |

### 5.3. Courier (`/courier/*`)

| Метод | Путь | Параметры / тело | Ответ |
|---|---|---|---|
| GET | `/courier/deliveries` | `page`, `pageSize`, `status?` | `DeliveryPage` |
| GET | `/courier/deliveries/{deliveryId}` | — | `Delivery` |
| POST | `/courier/deliveries/{deliveryId}/delivered` | `Idempotency-Key` | `202 DeliveryAccepted` |

### 5.4. Ошибки — RFC 7807

Все ошибки — `application/problem+json` со следующими полями:

| Поле | Тип | Обязательно | Пример | Комментарий |
|---|---|---|---|---|
| `type` | string (uri) | да | `about:blank` | Категория ошибки |
| `title` | string | да | `Conflict` | Краткое описание |
| `status` | integer (400–599) | да | `409` | HTTP-код |
| `detail` | string | нет | `insufficient quantity for product ...` | **Строка, не массив** — per-field ошибок нет |
| `instance` | string | нет | `/customer/orders` | URI запроса |
| `traceId` | string (uuid) | нет | `...` | Для трассировки |

Коды и когда они приходят:

| Код | Когда | Что показывает фронт |
|---|---|---|
| `400` | POST без `Idempotency-Key` | Общий `ProblemView` (обычно не доходит — `client.ts` бросает раньше) |
| `401` | Нет любого из `X-User-Id` / `X-User-Role` | `ProblemView` + модалка `DevAuthBar` |
| `403` | Чужой ресурс | `ProblemView` + редирект |
| `404` | Ресурс не найден | `ProblemView` + ссылка в каталог |
| `409` | Конфликт состояния (остаток, повторная отгрузка/доставка) | `ProblemView` с retry |
| `422` | Семантическая ошибка | `ProblemView` над формой |
| `502` | BFF получил некорректный ответ от core | `ProblemView` «BFF недоступен» + retry |
| `503` | BFF/Kafka/core недоступен | `ProblemView` с retry |
| `504` / `status: 0` | Клиентский таймаут или сеть | `ProblemView` с retry; `status: 0` — «нет сети» |

### 5.5. SSE-контракт

Endpoint: `GET /customer/orders/{orderId}/stream`, `Content-Type: text/event-stream`.

Формат кадра:

- `event: status`
- `id: <version>` (version заказа)
- `data:` JSON с полями `orderId` (uuid), `status` (`OrderStatus`), `fromStatus` (опционально), `changedAt` (ISO 8601), `version` (integer).

Heartbeat: комментарий `: ping` каждые 15 секунд.

**Auth:** заголовки `X-User-Id` / `X-User-Role` (query-параметра нет → `EventSource` не подходит, нужен `@microsoft/fetch-event-source`).

**Реконнект:** клиент присылает `Last-Event-ID: <version>`. BFF парсит его как
positive integer (иначе игнорирует) и отдаёт snapshot **только если** `Last-Event-ID`
отсутствует или меньше `snapshot.version`; затем продолжает live-поток. Snapshot —
тот же кадр `event: status` с `id = version`.

### 5.6. Idempotency

Все POST требуют `Idempotency-Key: <uuid>`:

- `orderId = uuid5(Idempotency-Key)` — повтор с тем же ключом → тот же заказ.
- Фронт генерирует ключ **один раз при открытии формы**, хранит в state до успешного submit. Повторный клик — безопасен.
- `client.ts` бросает `Error`, если POST идёт без `Idempotency-Key`, **до** `fetch`.

---

## 6. Фронтенд — архитектура

### 6.1. Monorepo (workspaces)

Структура:

- `frontends/customer-app/`
- `frontends/seller-app/`
- `frontends/courier-app/`
- `packages/frontend-kit/`

Root `package.json` — private, workspaces `["frontends/*", "packages/frontend-kit"]`, скрипты: `dev:customer`, `dev:seller`, `dev:courier`, `build`, `lint`, `typecheck`, `test`, `gen:types`.

### 6.2. Пакет `@python-ee/frontend-kit`

Публичный вход — `packages/frontend-kit/src/index.ts`. Экспортирует:

- `Identity`, `Problem`, `ApiClient`, `ApiError`, `createApiClient`, `makeIdempotencyKey`;
- `DevAuthProvider`, `useDevAuth`, `DEV_AUTH_STORAGE_KEY`;
- `useSSE`;
- `Button`, `Input`, `PageState`, `ProblemView`;
- типы `components`, `paths`, `operations` (реэкспорт из `generated.ts`).

### 6.3. Vite proxy (dev)

| App | Порт | Proxy | BFF |
|---|---|---|---|
| customer-app | 5173 | `/customer` | `localhost:8001` |
| seller-app | 5174 | `/seller` | `localhost:8002` |
| courier-app | 5175 | `/courier` | `localhost:8003` |

`baseUrl: ''` в `createApiClient` — относительные пути. CORS в `bff-kit` **не трогаем** (dev через proxy).

### 6.4. Порядок провайдеров (app)

1. `QueryClientProvider` (retry: 1, refetchOnWindowFocus: false, staleTime: 30s).
2. `DevAuthProvider` (defaultIdentity = seed-пользователь приложения).
3. `ApiClientProvider` (клиент пересоздаётся при смене identity).
4. `App` (BrowserRouter).

### 6.5. Маршруты customer-app

| Путь | Страница | Функционал |
|---|---|---|
| `/` | `CatalogPage` | `GET /customer/catalog`, пагинация, поиск |
| `/catalog/:productId` | `ProductPage` | Карточка + quantity |
| `/cart` | `CartPage` | Локальная корзина + «Оформить» |
| `/checkout` | `CheckoutPage` | Форма + `POST /customer/orders` |
| `/orders` | `OrdersPage` | `GET /customer/orders` |
| `/orders/:orderId` | `OrderPage` | `GET /customer/orders/{id}` + SSE |

### 6.6. Маршруты seller-app

| Путь | Страница | Функционал |
|---|---|---|
| `/` | `OrdersPage` | `GET /seller/orders` + фильтр по статусу |
| `/orders/:orderId` | `OrderPage` | Карточка + «Отгрузить» |

### 6.7. Маршруты courier-app

| Путь | Страница | Функционал |
|---|---|---|
| `/` | `DeliveriesPage` | `GET /courier/deliveries` + фильтр |
| `/deliveries/:deliveryId` | `DeliveryPage` | Карточка + «Доставлено» |

---

## 7. frontend-kit — контракт

### 7.1. `createApiClient(opts)`

Параметры:

- `baseUrl?: string` — по умолчанию `''`.
- `getIdentity: () => Identity` — обязательный.
- `getRequestId?: () => string` — опциональный (для `X-Request-Id`).
- `defaultTimeoutMs?: number` — по умолчанию `10000`.

Возвращает `{ request, get, post }`:

- `get<T>(path, opts?)`
- `post<T>(path, body, opts?)` — требует `opts.headers['Idempotency-Key']`, иначе бросает.

Поведение:

- **Auth-заголовки** на каждый запрос: `X-User-Id`, `X-User-Role`, `X-Tenant-Id` (если задан), `X-Request-Id` (если `getRequestId` вернул).
- **Таймаут** — `AbortController` + `setTimeout`; на abort → `ApiError(504, genericProblem('Request timed out'))`.
- **Сетевая ошибка** (fetch reject, не abort) → `ApiError(0, genericProblem(0, message))`.
- **Idempotency-Key** обязателен только для `POST`; проверка идёт **до** `fetch`.
- **Ошибки:** `application/problem+json` → парсинг `Problem`; иначе — generic `{ type: 'about:blank', title: 'HTTP <status>', status }`.
- **204** → `undefined`; non-JSON content-type → `text()`.

### 7.2. `useSSE(url, opts)`

Параметры:

- `url: string | null`.
- `opts.headers: Record<string, string>` — auth-заголовки.
- `opts.reconnectKey?: string` — смена identity/токена должна пересоздавать поток.
- `opts.onEvent(data: T, lastId: string | null)`.
- `opts.onError?(err)`.
- `opts.backoffMs?: number[]` — по умолчанию `[1000, 2000, 4000, 8000, 16000]`.

Возвращает `{ state: 'idle' | 'connecting' | 'open' | 'error' | 'closed' }`.

Поведение:

- `@microsoft/fetch-event-source` (нативный `EventSource` не умеет заголовки).
- `Last-Event-ID` — сохраняется из `msg.id`, отправляется на реконнекте.
- Backoff: `[1s, 2s, 4s, 8s, 16s]`; после 5-й неудачи → `state: 'error'` (app переключается на polling).
- **Fatal (без ретрая):** 401/403/404 → `state: 'error'`.
- Cleanup: `controller.abort()` + `clearTimeout`.
- Effect зависит от `url` и `reconnectKey`; при их смене поток закрывается и открывается заново.

### 7.3. `DevAuthProvider`

- Context `{ identity, setIdentity }`.
- `localStorage` ключ: **`python-ee.identity`**.
- `readStored(fallback)` валидирует форму; при мусоре — fallback.
- `useDevAuth()` бросает вне провайдера.
- **Не инвалидирует query сам** — это делает app (`DevAuthBar`).

### 7.4. UI-компоненты

| Компонент | Пропсы | Особенности |
|---|---|---|
| `Button` | `variant: 'primary'\|'secondary'\|'danger'` + `ButtonHTMLAttributes` | `type="button"` по умолчанию; `disabled:opacity-50` |
| `Input` | `label`, `error?` + `InputHTMLAttributes` | `forwardRef`; `error` → `aria-invalid` + `aria-describedby` |
| `ProblemView` | `problem: Problem`, `onRetry?` | `role="alert"`; `title`/`detail`/`traceId`; кнопка «Повторить» |
| `PageState` | `loading?`, `error?`, `empty?`, `emptyMessage?`, `onRetry?`, `children` | Порядок: loading → error → empty → children |

---

## 8. Приложения

### 8.1. Общие технологии

- React 18 + Vite 5 + TypeScript strict.
- TanStack Query v5 (`retry: 1`, `refetchOnWindowFocus: false`, `staleTime: 30s`).
- React Router 6.
- Tailwind CSS v4 через `@tailwindcss/vite` (без `tailwind.config.js`).
- Vitest + jsdom; Playwright — e2e (корень `frontends/` или `tests/e2e/`).
- `optimizeDeps.exclude: ['@python-ee/frontend-kit']` — Vite не пре-бандлит TS-исходники workspace.

### 8.2. Tailwind v4 + workspace (критично)

В `styles.css` **каждого** app:

- `@import "tailwindcss";`
- `@source "../../../packages/frontend-kit/src";`

Причина: Tailwind v4 не заходит в `node_modules`, а `@python-ee/frontend-kit` — симлинк workspace. Без `@source` стили из `ui/*` не попадают в CSS.

### 8.3. DevAuthBar

- Показывает `userId.slice(0,8)…`, `role`, `tenantId`.
- Кнопка «Настройки» → модалка (`role="dialog"`, `aria-modal`).
- Поля: `userId`, `role` (`<select>`), `tenantId` (пустая строка → `undefined`).
- Сохранить: `setIdentity(draft)` → `ApiClientProvider` очищает кэш запросов
  (`queryClient.clear()`) → перезапрос с новыми заголовками. `queryKey` всех запросов
  включает `identityKey` (`userId:role:tenantId`), поэтому данные другой роли не переиспользуются.
- Дефолты по приложениям: customer — `CUSTOMER_ID` / `customer`; seller — `SELLER_ID` / `seller`; courier — `COURIER_ID` / `courier`.

### 8.4. Корзина (customer-app)

- `localStorage` ключ `python-ee.cart`, форма `{ [productId]: { name, quantity, addedUnitAmount, currency } }`.
  `name` хранится для отображения корзины без запроса каталога.
- API хука: `add`, `remove`, `updateQuantity`, `clear`; ошибки лимитов — через `lastError`.
- **Слияние дублей** (как в бэкенде): два add одного productId → одна позиция с суммой quantity.
- **Лимит `quantity ≤ 1000`** на позицию (OpenAPI `CreateOrderItem.quantity.maximum`).
- **Лимит `items ≤ 100`** на заказ (OpenAPI `CreateOrderRequest.items.maxItems`).
- **Валидация входа `addItem`:** `productId`/`name` непустые после `trim`, `addedUnitAmount`
  по `^\d+(\.\d{1,2})?$`, `currency` по `^[A-Z]{3}$`; иначе позиция не добавляется,
  `lastError = 'invalid_item'` (защита от порчи `localStorage` и падения `totalKopecks`).
- **Нормализация количества:** `Math.floor`, минимум 1; `updateQuantity ≤ 0` (включая `0.5`)
  удаляет позицию; `> 1000` → clamp + `quantity_limit`. Позиции с `quantity = 0` невозможны.
- Итог — в копейках (integer), вывод `"X.YY"`; `Money.amount` — десятичная **строка**, парсится без `parseFloat`-накопления ошибок.
- `addedUnitAmount` нужен, чтобы предупредить, если цена изменилась: `CartPage` одним запросом
  `GET /customer/catalog?pageSize=100` строит map по `productId` и сравнивает цены.
- После успешного `202` корзина очищается.

### 8.5. Checkout (customer-app)

- Поля формы: `deliveryAddress` (`country`, `city`, `street`, `building`, `apartment?`, `postalCode`), `recipient` (`name`, `phone`), `comment?`.
- Валидация по OpenAPI: `country` — ровно 2 символа; `postalCode` — 3..16; `phone` — `^\+?[0-9]{7,15}$`; `quantity` — 1..1000; `comment` — ≤ 1000; обязательные поля.
- `Idempotency-Key` генерируется **один раз при открытии формы** (`crypto.randomUUID()`); хранится в state до успешного submit. При `409` ключ **не меняется** — повтор безопасен.
- При успехе `202` → `navigate('/orders/' + orderId)`. **`statusUrl` из ответа — путь API**
  (`/customer/orders/{id}`), а не маршрут SPA, поэтому для навигации не используется.
- Ошибки: 422/409/503 → banner + retry; 404 → banner + ссылка в каталог.

### 8.6. OrderPage (customer-app)

- `GET /customer/orders/{id}` — snapshot.
- SSE через `useSSE`: `GET /customer/orders/{id}/stream`. Поток открывается **только после
  успешного snapshot** (`query.data`), иначе сразу после checkout можно получить ложный `404`
  (заказ ещё не виден в read-модели), который `useSSE` считает фатальным.
  При `open` — обновление статуса. При `error` — polling `GET /customer/orders/{id}` каждые 5 с,
  **кроме** случая, когда snapshot уже вернул 4xx (404/403/401): такой ответ терминален,
  polling не запускается.
- **Merge:** событие применяется, только если `event.version > current.version`; иначе игнорируется.
  При равной версии snapshot авторитетнее локального merge (`selectOrder`), а после применения
  более новой версии выполняется `refetch()` для подтягивания полного snapshot
  (`items[].shipped`, `shippedAt`, `deliveredAt`).
- Степпер статуса: `new → partially_shipped → shipped → delivered`.
- Показывать `createdAt`, `shippedAt`, `deliveredAt`.
- Dev-панель показывает `Last-Event-ID` (version) и состояние SSE.

### 8.7. Seller order page

- Карточка: `orderId`, `status`, `items` (только свои), `createdAt`, `shippedAt`, `deliveredAt`.
- Кнопка «Отгрузить» — **только если** `status ∈ {new, partially_shipped}` и в `items` есть хотя бы одна позиция с `shipped: false`.
- `POST /seller/orders/{id}/ship` с `Idempotency-Key` → `202`.
- `ShipAccepted` не содержит нового статуса; после `202` — polling `GET /seller/orders/{id}` до `shipped`/`partially_shipped`, плюс `invalidateQueries({ queryKey: ['sellerOrder', id] })`.
- `409` → banner (повторная отгрузка); `403` → banner + редирект.

**As-built (2026-12-10):**

- Условие остановки polling вынесено в `lib/sellerOrder.ts → nextPollIntervalMs`:
  2 с, пока `shipAccepted && !pollTimedOut && !hasError && !isShipSettled(order)`.
  Таймаут — 60 с, после него баннер «Обновите позже» и кнопка «Обновить», polling выключается.
- **Повторная отгрузка.** BFF делает только preflight `GET` и публикует команду, поэтому
  повторный `POST .../ship` отвечает `202`, а доменная ошибка «позиции уже отгружены»
  уходит в `orders.commands.ship.v1.dlq.v1`; состояние заказа не меняется.
  UI не показывает кнопку при `canShip = false`, так что в обычном сценарии повтора нет.
  Обработка `409` в `OrderPage` оставлена как защита (баннер + `refetch`), но в текущем
  контракте BFF этот код не возвращает.
- `SellerOrder` не содержит `totalAmount` и PII: итог считается по своим позициям
  (`sellerTotalKopecks`, целые копейки), валюта берётся из первой позиции.

### 8.8. Courier delivery page

- Карточка: `address`, `recipient`, `orderSummary.items` (productId, name, quantity — **без цен**).
- Кнопка «Доставлено» — **только если** `status ∈ {assigned, picked_up}`; при `pending_assignment` кнопки нет.
- `POST /courier/deliveries/{id}/delivered` с `Idempotency-Key` → `202`.
- `DeliveryAccepted` не содержит нового статуса; после `202` — polling `GET /courier/deliveries/{id}` до `delivered`, плюс инвалидация списка.
- `409` → banner; `403` → banner.

**As-built (2026-12-10):**

- Условия вынесены в `lib/delivery.ts`: `canMarkDelivered` (`assigned`/`picked_up`),
  `isDeliverySettled` (`delivered`), `nextPollIntervalMs` (2 с, пока
  `accepted && !pollTimedOut && !hasError && !isDeliverySettled(delivery)`; `false` —
  до `202`, после таймаута 60 с и при ошибке). Таймаут-подсказка «Обновите позже».
- **Семантика BFF.** `POST .../delivered` делает preflight `GET`:
  `delivered` → идемпотентный `202` **без публикации** команды; `pending_assignment`/
  `failed` → `409 Conflict`; `assigned`/`picked_up` → `202` и публикация
  `delivery.commands.mark-delivered.v1`. Поэтому `409` в UI — реальный отказ
  (баннер + `refetch`), а не мёртвая ветка, как у seller.
- Доставка создаётся в core только при `order_status == shipped` и полном снапшоте,
  и сразу автоназначается наименее загруженному активному курьеру. `pending_assignment`
  в демо достижим только при отсутствии активных курьеров.
- `Idempotency-Key` — один на `deliveryId` (`useMemo` + точечный
  `eslint-disable-next-line`), пересоздаётся при смене `deliveryId`.
- PII (адрес/телефон) не логируется: `console.*` в приложении отсутствует; SSE не
  используется — у courier-BFF нет stream.

---

## 9. Соглашения и правила

### 9.1. Типы

- **Только из `generated.ts`** (`openapi-typescript`). Ничего не пишем руками.
- Импорт — `import type { components } from '@python-ee/frontend-kit'`, не из `src/api/generated` напрямую (сломает `exports`).
- **TS strict**, никаких `any` без причины и комментария.

### 9.2. Ошибки

- `Problem.detail` — **строка**, не массив. Per-field ошибок нет.
- Mapping: `401` → `DevAuthBar`; `403/404` → страница/редирект; `409/422/503` → banner + retry;
  `502` → «BFF недоступен»; `status: 0` → «нет сети».
- Не логировать PII (адрес, телефон, имя получателя) — ни в `console.*`, ни в тексты ошибок.

### 9.3. Idempotency

- `Idempotency-Key` — **один раз при открытии формы** (checkout/ship/delivered), не на каждый клик.
- `client.ts` бросает `Error`, если POST без `Idempotency-Key`, до `fetch`.

### 9.4. SSE

- Только `@microsoft/fetch-event-source`. Нативный `EventSource` не умеет заголовки.
- `Last-Event-ID` — из `msg.id` (version заказа).
- Backoff `[1,2,4,8,16]s`; после 5-й неудачи — polling 5 с.

### 9.5. Dev / прод

- Dev — Vite proxy на 8001/8002/8003, `baseUrl: ''`, CORS не трогаем.
- Прод — nginx с `proxy_buffering off` (обязательно для SSE), `proxy_read_timeout 3600s`, `proxy_http_version 1.1`.

### 9.6. Логи

- Никаких `console.log` в production-коде (ESLint-правило `no-console`, allow `warn`/`error`).
- Для отладки — `logger.debug` из `frontend-kit` (при необходимости).

### 9.7. Доступность

- Кнопки — `<button>`.
- Формы — `<label>`.
- `aria-invalid` при ошибках.
- Модалки — `role="dialog"`, `aria-modal`.

### 9.8. Loading / empty / error

На каждой странице — через `PageState`:
- `loading` → «Загрузка…»
- `error` (Problem) → `ProblemView`
- `empty` → сообщение (по умолчанию «Пусто»)
- иначе — `children`

---

## 10. Текущее состояние

### 10.1. Фактическое состояние (as-built на 2026-12-10)

**Есть:**
- Root `package.json` с workspaces `frontends/*` + `packages/frontend-kit`, ESLint, Prettier,
  `package-lock.json`.
- `packages/frontend-kit`: `api/client.ts` (`authHeaders`, обязательный `Idempotency-Key`,
  `ApiError`, `makeIdempotencyKey`), `api/generated.ts`, `auth/DevAuthProvider.tsx`,
  `sse/useSSE.ts` (`reconnectKey`, backoff, fatal 401/403/404),
  `ui/Button|Input|PageState|ProblemView|StatusBadge`, `lib/money.ts`.
- `frontends/customer-app`: маршруты `/`, `/products/:productId`, `/cart`, `/checkout`, `/orders`,
  `/orders/:orderId`; `CartContext` на `localStorage` (атомарный state, лимиты 100/1000,
  валидация `invalid_item`); identity-зависимый кэш (`useIdentityKey` + инвалидация при смене
  identity); checkout с одноразовым `Idempotency-Key`; `OrderPage` с SSE, polling и
  snapshot-merge (`selectOrder`).
- `frontends/seller-app` (F2): порт `5174`, proxy `/seller` → `8002`, dev identity
  `seller / 1111… / tenant-1`; маршруты `/` (`OrdersPage`: список, фильтр статуса в URL,
  пагинация, сумма по своим позициям) и `/orders/:orderId` (`OrderPage`: позиции продавца,
  «Отгрузить» при `canShip`, polling после `202` через `nextPollIntervalMs`, 409-защита,
  без PII и без `totalAmount`). Identity-кэш — как в customer.
- `frontends/courier-app` (F3): порт `5175`, proxy `/courier` → `8003`, dev identity
  `courier / 3333… / tenant-1`; маршруты `/` (`DeliveriesPage`: список, фильтр статуса в URL,
  пагинация) и `/deliveries/:deliveryId` (`DeliveryPage`: адрес, получатель, состав без цен,
  «Доставлено» при `canMarkDelivered`, polling после `202` через `nextPollIntervalMs`,
  409-баннер + `refetch`). Identity-кэш — копия seller.
- Тесты: **132** (customer-app 60: `cart`/`checkout`/`order`; seller-app 32:
  `sellerOrder`/polling; courier-app 17: `delivery`/polling/адрес; kit 23:
  `money`/`client`).

**Проверено вживую (2026-12-08/10):**
- customer: каталог → товар → корзина → checkout `202` → страница заказа, корзина очищается;
- customer: snapshot `404 → 200` (retry) → SSE `state: open`; ship → «Отгружен» (`lastEventId: 2`),
  deliver → «Доставлен» (`lastEventId: 3`), список заказов с суммами;
- customer ↔ seller: неверная роль даёт `403` в обоих SPA; возврат — свежий список;
- seller: список 9 заказов (только свои позиции, суммы в копейках), фильтр `?status=new` →
  1, `?status=shipped` → 4, мусор в URL → «Все»;
- seller: ship из UI → `POST …/ship` `202` → баннер «Отгрузка принята» → polling `GET` ×2 →
  «Отгружен», `shippedAt`, позиция «Отгружен», кнопка исчезает; после завершения polling
  прекращается (за 7 с — ни одного нового GET);
- seller: несуществующий заказ → `404` `ProblemView`; `courier` → `403`;
- courier: список 13 доставок, `?status=assigned` → 7 (все карточки «Назначен курьер»,
  кнопка фильтра `aria-pressed`), «Назад/Вперёд» корректно disabled при 13 < 20;
- courier: карточка — `RU, 101000, Москва, Тверская, 7-12`, получатель, `Widget × 1`,
  «Позиций: 1», цен нет; «Доставлено» → баннер «Доставка принята» → polling →
  «Доставлен» + `deliveredAt`, кнопка исчезает; заказ у customer становится `delivered`;
- courier: независимый e2e (checkout → ship → assigned → delivered): `202`, повтор с тем же
  `Idempotency-Key` → снова `202`, в `Delivery` нет price-полей; `customer` → `403`,
  случайный `deliveryId` → `404`; возврат роли → список восстанавливается без перезагрузки.

**Ограничения:**
- автоматизированный Playwright full-flow — F4;
  nginx/compose для SPA и frontend CI — F5.

### 10.2. Что дальше

F0–F3 закрыты. Ближайшая цель — **F4: Playwright full-flow на compose**
(customer checkout → seller ship → courier delivered → customer SSE). Фазы F0–F5 — §12.

---

## 11. Блокеры и риски

### 11.1. Блокеры фронта (F0)

| # | Проблема | Влияние |
|---|---|---|
| F-B1 | `ui/Button.tsx` пуст | Не собирается kit и все приложения |
| F-B2 | Неверные пути `auth/DevAuthProvider`, `api/context`, `CatalogPage` | `typecheck`/`build` падают |
| F-B3 | Нет `seller-app`/`courier-app` | Нельзя показать роли seller/courier |
| F-B4 | Нет тестов и frontend-CI | Ошибки не ловятся до ревью |
| F-B5 | `useSSE` не зависит от identity | После смены identity поток остаётся со старыми заголовками |
| F-B6 | `generated.ts` может дрейфовать от OpenAPI | Типы расходятся с контрактом |
| F-B7 | Повторяемость e2e: seed не восстанавливает остатки | Повторные прогоны истощают товар |
| F-B8 | SSE через proxy/nginx без `proxy_buffering off` | Поток буферизуется, статус не приходит |

**Статус на 2026-12-10:** F-B1, F-B2 и F-B5 закрыты в F0/F1. F-B3 закрыт для seller (F2)
и courier (F3). F-B4 частично: тесты есть (132), frontend-CI появится в F5.
F-B6 — постоянный риск: после изменения контракта выполнять `npm run gen:types`.
F-B7 и F-B8 — F4/F5.

### 11.2. Риски фронта

| # | Риск | Митигация |
|---|---|---|
| F1 | Tailwind v4 + workspace без `@source` | `@source` уже добавлен |
| F2 | `optimizeDeps.exclude` не хватает | При проблеме — `resolve.alias` |
| F3 | `crypto.randomUUID()` недоступен | Fallback в `makeIdempotencyKey` |
| F4 | Таймаут 10 с на холодный старт BFF | `defaultTimeoutMs` конфигурируем |
| F5 | PII в логах/ошибках | Ревью + ESLint `no-console` |

---

## 12. План реализации

| Фаза | Содержание | DoD |
|---|---|---|
| **F0** | Починить каркас: `Button`, пути, `CatalogPage`, тесты kit, smoke customer | `npm ci && lint && typecheck && test && build` зелёные; каталог открывается |
| **F1** | Customer: `ProductPage`, `useCart`, `CartPage`, `CartBadge`, `CheckoutPage`, `OrdersPage`, `OrderPage` + SSE | Сквозной сценарий покупателя (ручной); Vitest |
| **F2** | Seller: каркас, `OrdersPage`, `OrderPage`, ship | Ship из UI → `202` → статус меняется |
| **F3** | Courier: каркас, `DeliveriesPage`, `DeliveryPage`, delivered | Delivered из UI → `202` → статус меняется |
| **F4** | Playwright full-flow на compose | Customer → seller → courier → customer SSE |
| **F5** | Docker/nginx, frontend CI, README | `docker compose up` → 3000/3001/3002; CI job зелёный |

**Порядок:** F0 → F1 → F2 → F3 → F4 → F5. Docker/CI — после UI-фаз (решение
зафиксировано 2026-12-07).

**Состояние на 2026-12-10:** F0 ✅, F1 ✅, F2 ✅, F3 ✅ (132 теста, courier delivered
проверен вживую), F4–F5 ⏳.

---

## 13. Требования к качеству

### 13.1. TypeScript

- **strict** — обязательно.
- Никаких `any` без причины и комментария.
- Типы — только из `generated.ts`.

### 13.2. ESLint

- `@eslint/js`, `typescript-eslint`, `react-hooks`, `react-refresh`.
- `no-console`: allow `warn`/`error`.
- `react-refresh/only-export-components`: warn (allow constant export).

### 13.3. Prettier

- Форматирование — через Prettier.

### 13.4. Тесты

- **Vitest (kit):** `client.ts` — auth-заголовки, POST без ключа, `problem+json`,
  non-JSON 5xx, `204`, timeout/abort. `useSSE` — парсинг кадра, `Last-Event-ID`,
  fatal 401/403/404, backoff.
- **Vitest (app):** `useCart` — merge, лимиты, kopecks; smoke страниц
  loading/error/empty/data.
- **Playwright:** `tests/e2e/checkout.spec.ts` (customer) и
  `tests/e2e/full-flow.spec.ts` (customer → seller → courier → customer SSE).

### 13.5. Доступность

- Кнопки — `<button>`, не `<div onClick>`.
- Формы — `<label>`.
- `aria-invalid` при ошибках.
- Модалки — `role="dialog"`, `aria-modal`.
- Не тратим много, но база соблюдается.

### 13.6. PII

- Адрес, телефон, имя получателя — **никогда** в `console.*`, в текстах ошибок, в URL.
- Логировать можно `orderId`, `deliveryId`, `messageId`, `correlationId`.

---

## 14. Чек-лист приёмки (F0)

### 14.1. Структура

- [ ] Root `package.json` с workspaces `frontends/*` + `packages/frontend-kit`.
- [ ] `eslint.config.js` (flat), `no-console` allow `warn`/`error`.
- [ ] `customer-app` с `name`/`port`/`proxy`/`title`.
- [ ] `seller-app`/`courier-app` — на F2/F3.

### 14.2. frontend-kit

- [ ] `api/client.ts`: POST без `Idempotency-Key` бросает **до** `fetch`.
- [ ] `api/client.ts`: `Problem = components['schemas']['Problem']` (не дублирование).
- [ ] `api/client.ts`: 4xx `problem+json` → `ApiError`; 5xx non-JSON → generic.
- [ ] `auth`: `localStorage` ключ **`python-ee.identity`**; валидация формы.
- [ ] `useSSE`: `@microsoft/fetch-event-source`; `Last-Event-ID` из `msg.id`; backoff `[1,2,4,8,16]s`; fatal 401/403/404; `reconnectKey`.
- [ ] `ui/*`: `Button` (`type="button"` default), `Input` (`aria-invalid`), `PageState` (loading→error→empty), `ProblemView` (`role="alert"`).
- [ ] `index.ts`: `export type { components, paths, operations }` из `generated`.
- [ ] `vitest.config.ts` (`environment: 'node'`), `tests/api.test.ts` (6+ кейсов).

### 14.3. customer-app

- [ ] `styles.css`: `@import "tailwindcss";` + `@source "../../../packages/frontend-kit/src";`.
- [ ] `main.tsx`: порядок `QueryClient → DevAuth → ApiClient → App`.
- [ ] `DevAuthBar`: смена identity → `setIdentity` → `invalidateQueries()`.
- [ ] `CatalogPage`: `pageSize=20`, тип из `components['schemas']['CatalogPage']`, `empty` при `items.length === 0`.
- [ ] `ApiClientProvider`: `useMemo([identity])` — клиент пересоздаётся при смене identity.

### 14.4. Запуск

- [ ] `npm ci` (root) — успешно.
- [ ] `npm run dev:customer` → `5173` → 3 товара (или `ProblemView` при недоступном BFF).
- [ ] `npm run typecheck` — без ошибок во всех workspace.
- [ ] `npm run lint` — без ошибок.
- [ ] `npm run test` — зелёный.
- [ ] `npm run build` — зелёный.

### 14.5. Ограничения F0

- Seller/courier — на F2/F3.
- Docker/nginx/CI — на F5.
- Playwright full-flow — на F4.

### 14.6. Чек-лист приёмки F2 (seller-app)

- [ ] Workspace `frontends/seller-app`: `5174`, proxy `/seller` → `8002`, dev identity `seller / 1111… / tenant-1`.
- [ ] `npm run lint` / `typecheck` / `test` / `build` — зелёные; `npm run test` включает тесты seller-app.
- [ ] `/` — список заказов: только позиции продавца, суммы в копейках, дата, `StatusBadge`.
- [ ] Фильтр по статусу в URL (`?status=`), «Все» сбрасывает; мусор в URL → «Все»; пагинация по `total`.
- [ ] `/orders/:orderId` — карточка без PII и без `totalAmount`; «Сумма по вашим позициям».
- [ ] «Отгрузить» видна только при `canShip` (статус + неотгруженная позиция).
- [ ] Ship из UI → `202` → баннер «Отгрузка принята» → polling 2 с → «Отгружен», `shippedAt`, позиция «Отгружен»; кнопка исчезает.
- [ ] Повторная отгрузка через UI недоступна; `409`-ветка — защитная.
- [ ] Смена роли на `customer` → `403 Forbidden`; возврат на seller → свежий список.
- [ ] Несуществующий заказ → `404` `ProblemView`, polling не запускается.
- [ ] SSE не используется: seller-BFF не предоставляет stream; обновление только polling.

### 14.7. Чек-лист приёмки F3 (courier-app)

- [ ] Workspace `frontends/courier-app`: `5175`, proxy `/courier` → `8003`, dev identity `courier / 3333… / tenant-1`.
- [ ] `npm run lint` / `typecheck` / `test` / `build` — зелёные; `npm run test` включает тесты courier-app (17).
- [ ] `/` — список доставок: короткие id, `StatusBadge`, `orderId`, «Позиций: N», адрес кратко, дата; только доставки этого курьера.
- [ ] Фильтр по статусу в URL (`?status=`), «Все» сбрасывает `page=1`; мусор в URL → «Все»; пагинация по `total`, `pageSize=20`.
- [ ] `/deliveries/:deliveryId` — карточка: адрес одной строкой, получатель (имя/телефон), состав `name × quantity`, «Позиций: N»; **цен нет**.
- [ ] «Доставлено» видна только при `canMarkDelivered` (`assigned`/`picked_up`); при `pending_assignment`/`delivered`/`failed` кнопки нет; `disabled` во время мутации.
- [ ] Delivered из UI → `202` → баннер «Доставка принята» → polling 2 с → «Доставлен», `deliveredAt`; кнопка исчезает; список инвалидируется; заказ у customer — `delivered`.
- [ ] Повторный клик/повтор с тем же `Idempotency-Key` → `202` (идемпотентно), ошибки нет.
- [ ] `409` → `role="alert"` «Доставку нельзя отметить: недопустимый статус» + `refetch` (реальная ветка для `pending_assignment`/`failed`).
- [ ] Смена роли на `customer` → `403 ProblemView`; возврат на courier → список восстанавливается без перезагрузки.
- [ ] Несуществующий `deliveryId` → `404` `ProblemView`; polling не запускается.
- [ ] PII не логируется (`console.*` отсутствует); SSE не используется — у courier-BFF нет stream.

---

## 15. Ссылки

- `doc/contracts/bff-openapi.yaml` — публичный HTTP-контракт BFF.
- `doc/contracts/core-read-api.md` — внутренний read API ядра.
- `doc/contracts/topics.md` — каталог Kafka-топиков.
- `doc/contracts/manifest.md` + `manifest.schema.json` — клиентский манифест.
- `doc/contracts/events/*.schema.json` — контракты событий.
- `doc/mvp-scope.md` — объём MVP, acceptance criteria.
- `doc/architecture.md` — архитектура бэкенда.
- `doc/docsfrontend-prompt.md` — историческая пошаговая инструкция (не нормативная).
- `README.md` — быстрый старт бэкенда.
- `core/src/shared/demo/seed.py` — seed-данные.
- `clients/customer-bff/src/customer_bff/orders.py` — фактический checkout и SSE.
- `clients/{customer,seller,courier}-bff/src/*/main.py` — entrypoint’ы BFF.

---

## 16. Данные и кэш

### 16.1. Query keys

| Данные | Ключ |
|---|---|
| Каталог | `['catalog', identityKey, { page, pageSize, q, sellerId }]` |
| Товар | `['catalog', identityKey, productId]` |
| Заказы покупателя | `['customerOrders', identityKey, { page, pageSize, status }]` |
| Заказ покупателя | `['customerOrder', identityKey, orderId]` |
| Заказы продавца | `['sellerOrders', identityKey, { page, pageSize, status }]` |
| Заказ продавца | `['sellerOrder', identityKey, orderId]` |
| Доставки курьера | `['courierDeliveries', identityKey, { page, status }]` |
| Доставка курьера | `['courierDelivery', identityKey, deliveryId]` |

`identityKey = userId:role:tenantId` (`hooks/useIdentityKey.ts`). Смена identity инвалидирует
все запросы (`invalidateQueries()` в `ApiClientProvider`); `queryClient.clear()` не используется.

### 16.2. Инвалидация после POST

| Действие | Инвалидировать |
|---|---|
| `POST /customer/orders` | `['customerOrders']`, `['catalog']` |
| `POST /seller/orders/{id}/ship` | `['sellerOrder', id]`, `['sellerOrders']` |
| `POST /courier/deliveries/{id}/delivered` | `['courierDelivery', id]`, `['courierDeliveries']` |

### 16.3. Слияние SSE

- Snapshot и события содержат `version`.
- Применять событие только при `event.version > current.version`.
- `Last-Event-ID` хранить в состоянии страницы и передавать в `useSSE`.
- При `state === 'error'` — polling `GET` каждые 5 с; после успешного ответа
  можно попробовать снова открыть SSE.

---

## 17. Окружения и деплой

### 17.1. Dev

| App | Порт | Proxy | BFF |
|---|---|---|---|
| customer-app | 5173 | `/customer` | `localhost:8001` |
| seller-app | 5174 | `/seller` | `localhost:8002` |
| courier-app | 5175 | `/courier` | `localhost:8003` |

`baseUrl: ''`, относительные пути. CORS не трогаем.

### 17.2. Prod

- nginx для каждого SPA.
- Обязательно: `proxy_buffering off`, `proxy_read_timeout 3600s`,
  `proxy_http_version 1.1`, `proxy_set_header Connection ''`.
- Порты приложений: 3000/3001/3002.
- `VITE_API_BASE_URL` — опционально; по умолчанию пусто (same-origin).

---

## 18. Тест-план

| Уровень | Что проверяем |
|---|---|
| Unit (Vitest) | `client.ts`, `useSSE`, `useCart`, money |
| Component (Vitest + jsdom) | loading/error/empty/data на страницах |
| Integration (Playwright) | customer checkout → seller ship → courier delivered → SSE |
| Негативные | 401/403/404/409, повторный POST с тем же ключом |
| Повторяемость | `docker compose down -v` + seed перед e2e |

---

## 19. Definition of Done фронта

- [ ] `npm ci && npm run lint && npm run typecheck && npm run test && npm run build` — зелёные.
- [ ] `generated.ts` соответствует `bff-openapi.yaml` (проверка drift в CI).
- [ ] Все три приложения запускаются через compose.
- [ ] Сквозной сценарий проходит в Playwright.
- [ ] Нет `console.log`; PII не логируется.
- [ ] Базовые a11y-требования выполнены.
- [ ] README обновлён.