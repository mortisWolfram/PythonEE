# Инструкция: фронтенды PythonEE (customer, seller, courier)

Ты — senior frontend-инженер. Задача: реализовать три SPA (customer, seller, courier) для маркетплейса PythonEE, чтобы прошёл полный сквозной сценарий: покупатель оформляет заказ → продавец отгружает → курьер доставляет → покупатель видит статус в реальном времени.

Репозиторий: https://github.com/mortisWolfram/PythonEE (ветка `Step-3` или актуальная рабочая).

## 0. Контекст бэкенда — прочитай перед началом

Что уже есть и работает:

- **Ядро** (`core/`) — FastAPI + Kafka + Postgres. Поднимается через `docker compose up -d --build` на `http://localhost:8000`.
- **Три BFF** — тонкий HTTP-слой над ядром, по одному на клиента:
  - `customer-bff` → `http://localhost:8001`
  - `seller-bff` → `http://localhost:8002`
  - `courier-bff` → `http://localhost:8003`
- **OpenAPI BFF** — единственный публичный контракт: `doc/contracts/bff-openapi.yaml`. Читай его целиком.
- **Контракты событий** — `doc/contracts/events/*.schema.json` (для понимания SSE и статусов).
- **Seed-данные** — `core/src/shared/demo/seed.py`:
  - `SELLER_ID   = 11111111-1111-4111-8111-111111111111`
  - `CUSTOMER_ID = 22222222-2222-4222-8222-222222222222`
  - `COURIER_ID  = 33333333-3333-4333-8333-333333333333`
  - Три продукта: `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01..03`
- **Auth-stub** — BFF доверяет заголовкам `X-User-Id`, `X-User-Role`, `X-Tenant-Id`. Логина/регистрации нет.
- **Статусы заказа** — `new`, `partially_shipped`, `shipped`, `delivered`.
- **Статусы доставки** — `pending_assignment`, `assigned`, `picked_up`, `delivered`, `failed`.
- **SSE для покупателя** — `GET /customer/orders/{orderId}/stream`, `text/event-stream`, событие `status`, `id` = `version`, `Last-Event-ID` для реконнекта.
- **Идемпотентность** — все POST требуют `Idempotency-Key: <uuid>`. Повтор с тем же ключом безопасен.

**Перед началом работы:**

1. Прочитай `doc/contracts/bff-openapi.yaml` — это единственный источник истины по HTTP-эндпоинтам, схемам, кодам ответов.
2. Прочитай `doc/mvp-scope.md` §2 (in scope) и §5 (сквозной сценарий) — что именно должен уметь каждый кабинет.
3. Запусти `docker compose up -d --build` и убедись, что все `/health` отвечают (`curl http://localhost:8001/health` и т.д.).
4. Проверь `curl -H "X-User-Id: 22222222-2222-4222-8222-222222222222" -H "X-User-Role: customer" http://localhost:8001/customer/catalog` — должен вернуть три товара из seed.

Если что-то из этого не работает — **остановись, напиши в чат, что именно сломано**. Не начинай фронтенд на сломанном бэкенде.

## 1. Стек

- **React 18+ + Vite + TypeScript** (strict mode).
- **React Router 6+** — роутинг.
- **TanStack Query (React Query) v5** — fetching, кэш, рефетч, состояние загрузки/ошибки. Это упростит код и даст консистентное поведение.
- **Native fetch** через обёртку в `frontend-kit` (не axios).
- **EventSource** (встроенный) для SSE.
- **CSS**: обычные CSS Modules **или** Tailwind. Выбери одно и зафиксируй в README. Рекомендую Tailwind — быстрее для demo.
- **Vitest + React Testing Library** — unit/smoke.
- **Playwright** — e2e (один сквозной тест).
- **openapi-typescript** — генерация TS-типов из `bff-openapi.yaml`.
- **ESLint + Prettier** — по аналогии с Python-частью (ruff).

**Не используй:** Redux, MobX, styled-components, Material UI, Ant Design. Для demo — минимализм.

## 2. Структура репозитория

```
frontends/
├── customer-app/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tsconfig.json
│   ├── index.html
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── src/
│   │   ├── main.tsx
│   │   ├── App.tsx
│   │   ├── pages/
│   │   │   ├── CatalogPage.tsx
│   │   │   ├── ProductPage.tsx
│   │   │   ├── CartPage.tsx
│   │   │   ├── CheckoutPage.tsx
│   │   │   ├── OrdersPage.tsx
│   │   │   └── OrderPage.tsx
│   │   ├── components/
│   │   │   ├── Layout.tsx
│   │   │   ├── DevAuthBar.tsx
│   │   │   └── CartBadge.tsx
│   │   └── cart/
│   │       └── useCart.ts
│   └── tests/
│       ├── smoke.test.tsx
│       └── e2e/
│           └── checkout.spec.ts
├── seller-app/    (аналогично)
└── courier-app/   (аналогично)

packages/frontend-kit/
├── package.json
├── tsconfig.json
└── src/
    ├── index.ts
    ├── api/
    │   ├── client.ts          # fetch-обёртка с auth-заголовками и RFC 7807
    │   ├── generated.ts       # openapi-typescript output
    │   └── index.ts
    ├── auth/
    │   ├── DevAuthProvider.tsx
    │   └── useDevAuth.ts
    ├── sse/
    │   └── useSSE.ts
    ├── ui/
    │   ├── Button.tsx
    │   ├── Input.tsx
    │   ├── PageState.tsx      # loading/empty/error
    │   └── ProblemView.tsx    # рендер RFC 7807
    └── styles/
        └── base.css

package.json           # корневой, с workspaces
```

**Корневой `package.json`** (новый, рядом с `pyproject.toml`):

```json
{
  "name": "python-ee-frontends",
  "private": true,
  "workspaces": ["frontends/*", "packages/frontend-kit"],
  "scripts": {
    "dev:customer": "npm run dev -w customer-app",
    "dev:seller":   "npm run dev -w seller-app",
    "dev:courier":  "npm run dev -w courier-app",
    "build":        "npm run build --workspaces --if-present",
    "lint":         "npm run lint --workspaces --if-present",
    "typecheck":    "npm run typecheck --workspaces --if-present",
    "test":         "npm run test --workspaces --if-present",
    "gen:types":    "openapi-typescript doc/contracts/bff-openapi.yaml -o packages/frontend-kit/src/api/generated.ts"
  },
  "devDependencies": {
    "openapi-typescript": "^7.4.0",
    "prettier": "^3.3.0"
  }
}
```

В каждом app `package.json` — зависимость `"@python-ee/frontend-kit": "*"`.

## 3. `frontend-kit` — обязательный минимум

`frontend-kit` — не «на будущее», а то, что реально нужно всем трём приложениям **сразу**. Не добавляй туда ничего сверх списка ниже.

### `api/client.ts`

```typescript
// Псевдокод — реализуй полноценно.
export interface Identity {
  userId: string;
  role: 'customer' | 'seller' | 'courier';
  tenantId?: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public problem: Problem,   // RFC 7807
  ) { super(problem.title); }
}

export function createApiClient(opts: {
  baseUrl: string;              // '' — относительный путь
  getIdentity: () => Identity;
  getRequestId?: () => string;
}) {
  async function request<T>(path, init): Promise<T> {
    // 1. Собирает заголовки: X-User-Id, X-User-Role, X-Tenant-Id, X-Request-Id.
    // 2. Если init.method === 'POST' — требует Idempotency-Key в init.headers.
    // 3. AbortController с таймаутом 10s.
    // 4. На !response.ok: если content-type === application/problem+json,
    //    парсит Problem и бросает ApiError; иначе — ApiError со status и generic title.
    // 5. Возвращает response.json() с типом T.
  }
  return { get: ..., post: ... };
}
```

**Типы** — из `generated.ts` (openapi-typescript). Не пиши руками.

### `auth/DevAuthProvider.tsx`

- Контекст с `identity: Identity` и `setIdentity`.
- Хранит в `localStorage` под ключом `python-ee.identity`.
- Дефолты передаются через props (`defaultIdentity`), чтобы каждый app задал свои seed-ID.
- Экспортирует `useDevAuth()`.

### `sse/useSSE.ts`

```typescript
// Псевдокод.
export function useSSE<T>(url: string | null, opts: {
  headers: Record<string, string>;   // X-User-Id, X-User-Role
  onEvent: (data: T, lastId: string | null) => void;
  onError?: (err: Event) => void;
}): { state: 'connecting' | 'open' | 'error' | 'closed' };
```

- Использует `EventSource`, но **важно:** нативный `EventSource` не умеет слать кастомные заголовки (`X-User-Id`).
- Решение: либо BFF должен принимать identity в query (`?userId=...&role=...`) — **уточни в `bff-openapi.yaml`, как SSE-эндпоинт получает auth**; либо используй `event-source-polyfill` / `fetch-event-source` (пакет `@microsoft/fetch-event-source`), который поддерживает заголовки и `Last-Event-ID`.
- **Рекомендация:** используй `@microsoft/fetch-event-source` — он даёт контроль над заголовками, реконнектом и `Last-Event-ID` из коробки.
- Хук должен: при `onerror` реконнектить с экспоненциальным backoff (1s, 2s, 4s… до 30s), после 5 неудач переходить в `state: 'error'` и отдавать управление polling-fallback.

### `ui/`

- `PageState` — обёртка для loading/empty/error с `children` для success.
- `ProblemView` — рендерит RFC 7807: `title`, `detail`, `traceId`.
- `Button`, `Input` — минимальные, с базовыми стилями.
- Без дизайн-системы. Не трать на это время.

## 4. Dev-режим: CORS / прокси

Каждый app в dev-режиме работает на своём порту:
- `customer-app` → 5173
- `seller-app` → 5174
- `courier-app` → 5175

**Vite proxy** в каждом `vite.config.ts`:

```typescript
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/customer': { target: 'http://localhost:8001', changeOrigin: true },
    },
  },
});
```

`baseUrl` в `createApiClient` — `''` (относительные пути). Vite проксирует на нужный BFF. **CORS в bff-kit не трогай** в этой итерации.

## 5. Фаза A: customer-app (P0)

### Маршруты

| Путь | Страница | Что делает |
|---|---|---|
| `/` | `CatalogPage` | `GET /customer/catalog?page&pageSize&q` |
| `/catalog/:productId` | `ProductPage` | `GET /customer/catalog/{productId}` |
| `/cart` | `CartPage` | Локальная корзина + кнопка «Оформить» |
| `/checkout` | `CheckoutPage` | Форма + `POST /customer/orders` |
| `/orders` | `OrdersPage` | `GET /customer/orders` |
| `/orders/:orderId` | `OrderPage` | `GET /customer/orders/{id}` + SSE |

### Функциональность

**`CatalogPage`:**
- Сетка карточек: `name`, `price`, `availableQuantity`, кнопка «В корзину».
- Пагинация: «Назад/Вперёд», `page` в URL search params (`useSearchParams`).
- Поиск `q` с debounce 300 мс, тоже в URL.
- Пустое состояние: «Товары не найдены».

**`ProductPage`:**
- Все поля, кнопка «В корзину» с выбором quantity.
- 404 → `ProblemView`.

**`CartPage` + `useCart`:**
- `localStorage` ключ `python-ee.cart` — `{ [productId]: quantity }`.
- `add`, `remove`, `updateQuantity`, `clear`.
- **Слияние дублей** (как в бэкенде: два add одного productId → одна позиция с суммой quantity).
- **Лимит quantity ≤ 1000** (см. OpenAPI `CreateOrderItem.quantity.maximum`).
- На странице: таблица позиций, актуальные цены из каталога (запроси `GET /customer/catalog/{id}` для каждой позиции — TanStack Query закэширует), итог.
- Если цена изменилась с момента добавления — покажи предупреждение «Цена изменилась, актуальная: X».

**`CheckoutPage`:**
- Поля формы (см. `CreateOrderRequest` в OpenAPI): `deliveryAddress` (country, city, street, building, apartment, postalCode), `recipient` (name, phone), `comment`.
- Клиентская валидация по тем же правилам, что в схеме: `country` — 2 символа, `phone` — `^\+?[0-9]{7,15}$`, обязательные поля.
- `Idempotency-Key` генерируется **один раз** при открытии формы: `crypto.randomUUID()`. Сохраняй в state до успешного submit — повторный submit с тем же ключом безопасен.
- При успехе `202` → `router.push('/orders/' + orderId)`.
- Ошибки:
  - `422` → показать `detail` от BFF под соответствующими полями (если `detail` — массив Pydantic-ошибок).
  - `404` (товар не найден) → banner + предложение вернуться в каталог.
  - `409` (нет остатка) → banner.
  - `503` (BFF/Kafka недоступен) → banner с retry.
- Кнопка «Оформить» блокируется на время запроса (`isPending` из TanStack Query).

**`OrdersPage`:**
- Список заказов: `orderId`, `status`, `totalAmount`, `createdAt`.
- Клик → `/orders/:orderId`.

**`OrderPage`:**
- `GET /customer/orders/{id}` → snapshot (позиции, адрес, сумма, статус, `version`).
- SSE через `useSSE`: `GET /customer/orders/{id}/stream` (заголовки auth). При `open` — обновление статуса. При `error` — polling `GET /customer/orders/{id}` каждые 5 с.
- Отображение статуса как степпера: `new → partially_shipped → shipped → delivered`.
- Показывать `Last-Event-ID` (это `version`) в dev-панели для отладки.

**`DevAuthBar`:**
- В хедере: текущие `userId`, `role`, `tenantId`.
- Кнопка «Настройки» → модалка с полями. Дефолт: `CUSTOMER_ID`, `customer`, `tenant-1`.
- Изменение → сохранение в `localStorage` → `queryClient.invalidateQueries()`.

### Тесты customer-app

- **Vitest smoke:** рендер `CatalogPage` с мок-клиентом → видны карточки.
- **Playwright e2e** (`tests/e2e/checkout.spec.ts`):
  1. Открыть `/` → дождаться карточек.
  2. «В корзину» первой карточки.
  3. Перейти в `/cart` → нажать «Оформить».
  4. Заполнить форму валидными данными → submit.
  5. Дождаться `/orders/{id}` → увидеть `new`.
  6. **Вручную отправить ship-команду** через `curl` seller-bff (см. Фаза B, тот же seed seller).
  7. Дождаться SSE-события → статус `shipped`.
  8. **Вручную отправить delivered** через courier-bff.
  9. Дождаться → статус `delivered`.

## 6. Фаза B: seller-app (P0)

### Маршруты

| Путь | Страница | Что делает |
|---|---|---|
| `/` | `OrdersPage` | `GET /seller/orders?status&page&pageSize` |
| `/orders/:orderId` | `OrderPage` | `GET /seller/orders/{id}` + кнопка «Отгрузить» |

### Функциональность

**`OrdersPage`:**
- Таблица: `orderId`, `status`, `createdAt`, `items` (только свои позиции), кнопка «Открыть».
- Фильтр по статусу (`new`, `partially_shipped`, `shipped`, `delivered`).
- **Не показывай:** `customerId`, `deliveryAddress`, `recipient`, `totalAmount` — их нет в `SellerOrder` (см. OpenAPI), но проверь, что не пытаешься их запросить.

**`OrderPage`:**
- Карточка заказа: `orderId`, `status`, `items` (только свои), `createdAt`, `shippedAt`, `deliveredAt`.
- Кнопка «Отгрузить» — **только если** `status` в `new` или `partially_shipped`, и в `items` есть `shipped: false`.
- `POST /seller/orders/{id}/ship` с `Idempotency-Key` → `202 { orderId, statusUrl }`.
- После `202` — `queryClient.invalidateQueries({ queryKey: ['sellerOrder', id] })`, чтобы подтянуть актуальный статус (он может стать `partially_shipped` или `shipped`).
- `409` (повторная отгрузка) → banner.
- `403` (чужой заказ) → banner + редирект.

**`DevAuthBar`:** дефолт `SELLER_ID`, `seller`, `tenant-1`.

## 7. Фаза C: courier-app (P0)

### Маршруты

| Путь | Страница | Что делает |
|---|---|---|
| `/` | `DeliveriesPage` | `GET /courier/deliveries?status&page&pageSize` |
| `/deliveries/:deliveryId` | `DeliveryPage` | `GET /courier/deliveries/{id}` + «Доставлено» |

### Функциональность

**`DeliveriesPage`:**
- Таблица: `deliveryId`, `orderId`, `status`, `address.city`, `recipient.name`, `assignedAt`.
- Фильтр по статусу.
- Клик → `/deliveries/:id`.

**`DeliveryPage`:**
- Карточка: `address`, `recipient`, `orderSummary.items` (productId, name, quantity — **без цен**).
- Кнопка «Доставлено» — **только если** `status` в `assigned` или `picked_up`.
- `POST /courier/deliveries/{id}/delivered` с `Idempotency-Key` → `202`.
- После — инвалидация и редирект на список (или показ нового статуса).
- `409` → banner. `403` → banner.

**`DevAuthBar`:** дефолт `COURIER_ID`, `courier`, `tenant-1`.

**Важно:** доставка создаётся автоматически, когда заказ переходит в `shipped` (см. ADR-0008). Курьер не «берёт» заказ — он видит уже назначенные. Если в demo нет активного курьера (seed добавляет одного), delivery создастся и назначится. Проверь по логам `core.delivery` или через `GET /courier/deliveries`.

## 8. Фаза D: Docker + compose (P1)

### `Dockerfile` (один на все три app, параметризован через `--build-arg APP`)

```dockerfile
# frontends/Dockerfile (общий)
ARG APP=customer-app
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
COPY packages/frontend-kit/package.json packages/frontend-kit/
COPY frontends/${APP}/package.json frontends/${APP}/
RUN npm ci
COPY . .
RUN npm run gen:types
RUN npm run build -w ${APP}

FROM nginx:alpine
ARG APP=customer-app
COPY --from=build /app/frontends/${APP}/dist /usr/share/nginx/html
COPY frontends/${APP}/nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
```

### `nginx.conf` (per app, отличается только upstream)

```nginx
server {
    listen 80;
    root /usr/share/nginx/html;
    index index.html;

    location / {
        try_files $uri $uri/ /index.html;
    }

    location /customer/ {
        proxy_pass http://customer-bff:8001/customer/;
        proxy_buffering off;                       # для SSE
        proxy_read_timeout 3600s;
        proxy_set_header Connection '';
        proxy_http_version 1.1;
    }
}
```

`proxy_buffering off` — **обязательно** для SSE.

### `docker-compose.yml` — добавить три сервиса

```yaml
  customer-app:
    build:
      context: .
      dockerfile: frontends/Dockerfile
      args:
        APP: customer-app
    depends_on:
      - customer-bff
    ports: ["3000:80"]

  seller-app:
    build:
      context: .
      dockerfile: frontends/Dockerfile
      args:
        APP: seller-app
    depends_on:
      - seller-bff
    ports: ["3001:80"]

  courier-app:
    build:
      context: .
      dockerfile: frontends/Dockerfile
      args:
        APP: courier-app
    depends_on:
      - courier-bff
    ports: ["3002:80"]
```

## 9. Фаза E: CI (P1)

Добавь в `.github/workflows/ci.yml` job `frontend`:

```yaml
frontend:
  runs-on: ubuntu-latest
  steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-node@v4
      with: { node-version: '20', cache: 'npm' }
    - run: npm ci
    - run: npm run gen:types
    - run: npm run lint
    - run: npm run typecheck
    - run: npm run build
    - run: npm run test --workspaces --if-present
```

E2E (Playwright) — отдельный job, зависит от `frontend` и `docker compose up`.

## 10. Фаза F: e2e smoke (P1)

`tests/e2e/full-flow.spec.ts` в корне `frontends/` (или `tests/e2e/`):

1. `customer-app` (5173): открыть каталог → добавить товар → checkout → увидеть `new`.
2. Параллельно `seller-app` (5174): открыть `/` → дождаться заказа → ship.
3. `customer-app`: дождаться SSE `shipped`.
4. `courier-app` (5175): открыть `/` → дождаться доставки → delivered.
5. `customer-app`: дождаться SSE `delivered`.

Этот тест — **главный критерий готовности** всех трёх фронтов.

## 11. Требования к качеству

- **TypeScript strict.** Никаких `any` без причины и комментария.
- **ESLint** — по конфигу `@typescript-eslint`, `react-hooks`, `import`.
- **Prettier** — форматирование.
- **Нет `console.log`** в production-коде (ESLint-правило). Для отладки — `logger.debug` из `frontend-kit`.
- **Доступность:** кнопки — `<button>`, формы — `<label>`, `aria-invalid` при ошибках. Не трать много, но базу соблюдай.
- **Loading/empty/error** на каждой странице через `PageState`.
- **PII не логировать:** адрес, телефон, имя получателя — никогда не попадают в `console.*` или в тексты ошибок.
- **`Idempotency-Key`** — генерируется на открытие формы checkout/ship/delivered, не на каждый клик.

## 12. Порядок работы

Строго по шагам, после каждого — короткий отчёт в чат (≤10 строк).

1. **Inspect + подтверждение.** Прочитай `bff-openapi.yaml`, `mvp-scope.md`, `seed.py`. Запусти `docker compose up -d --build`, проверь `/health` всех BFF и `GET /customer/catalog` с seed-customer. В чате: 5 решений, которым будешь следовать, и любые расхождения. **Дождись «поехали».**
2. **Корневой `package.json`** (workspaces), `frontends/`, `packages/frontend-kit/` со скелетами `package.json` и `tsconfig.json`. `npm install`.
3. **`frontend-kit`:** `gen:types`, `client.ts`, `auth`, `useSSE`, `ui`, `styles`. Unit-тесты на `client.ts` (mock fetch).
4. **`customer-app`:** каркас Vite, `vite.config.ts` с proxy, `Layout`, `DevAuthBar`, `CatalogPage` (только список). Проверка: открыл 5173 — видишь три товара.
5. **`customer-app`:** `ProductPage`, `useCart`, `CartPage`, `CartBadge`.
6. **`customer-app`:** `CheckoutPage` + `POST /customer/orders`. Проверка: оформил заказ, увидел `orderId`.
7. **`customer-app`:** `OrdersPage`, `OrderPage` + SSE. Проверка: статус обновляется, если ship-нуть через curl.
8. **`seller-app`:** каркас + `OrdersPage` + `OrderPage` + ship. Проверка: ship из UI.
9. **`courier-app`:** каркас + `DeliveriesPage` + `DeliveryPage` + delivered. Проверка: delivered из UI.
10. **Docker + compose:** три сервиса, nginx-прокси, SSE через nginx. Проверка: `docker compose up --build` → 3000/3001/3002 работают.
11. **CI:** job `frontend`. Проверка: зелёный.
12. **E2E Playwright:** сценарий §10. Проверка: зелёный на `docker compose up`.

## 13. Что считаем успехом

- `docker compose up --build` поднимает всё: core, три BFF, три фронта, инфраструктуру.
- `http://localhost:3000` — customer-app: каталог, корзина, checkout, SSE-статус.
- `http://localhost:3001` — seller-app: список заказов, ship.
- `http://localhost:3002` — courier-app: список доставок, delivered.
- **Полный сквозной сценарий проходит вручную за ≤ 3 минуты:**
  1. Customer оформляет заказ.
  2. Seller видит заказ и отгружает.
  3. Customer видит `shipped` в реальном времени.
  4. Courier видит доставку и отмечает `delivered`.
  5. Customer видит `delivered` в реальном времени.
- E2E Playwright зелёный.
- `npm run lint`, `npm run typecheck`, `npm run build` — без ошибок во всех workspace.
- Никакой бизнес-логики на фронте сверх валидации форм и вычисления итога корзины.

## 14. Формат ответа

- После каждого шага — краткий отчёт (что сделано, что дальше).
- Ключевые фрагменты кода (`client.ts`, `useSSE`) — можно показать (≤30 строк), если хочешь уточнить.
- Полные листинги — только пути и краткое описание.
- В конце — сводка: список файлов, результаты команд, известные ограничения, TODO.

**Начинай с шага 1. Не пиши код, пока не получишь «поехали».**