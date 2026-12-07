# Документация PythonEE

## С чего начать

1. [`mvp-scope.md`](./mvp-scope.md) — что именно входит в MVP, сценарий,
   acceptance criteria и definition of done.
2. [`architecture.md`](./architecture.md) — как устроена система:
   модули, Kafka, read path, realtime (§8, ADR-0012), auth, DLQ.
3. [`adr/`](./adr/README.md) — принятые архитектурные решения.
4. [`contracts/`](./contracts/README.md) — OpenAPI, JSON Schema, топики,
   client manifest.

## Структура

```
doc/
├── mvp-scope.md          # контракт MVP
├── architecture.md       # архитектура (MVP)
├── adr/                  # Architecture Decision Records
│   ├── README.md
│   ├── 0001-monorepo.md
│   ├── ...
│   └── 0012-realtime-status-hub.md
└── contracts/
    ├── README.md
    ├── bff-openapi.yaml
    ├── core-read-api.md
    ├── topics.md
    ├── manifest.md
    ├── manifest.schema.json
    └── events/
        ├── README.md
        ├── envelope.schema.json
        ├── common.schema.json
        └── *.schema.json
```

## Принципы

- **Contract-first:** сначала спецификация, потом код.
- **Один источник истины:** статусы — ADR-0007, топики — `topics.md`,
  публичный API — `bff-openapi.yaml`.
- **ADR не переписываются:** изменения — через `Amended`/`Superseded`.
- **MVP-границы явные:** всё, что вне `mvp-scope.md`, не реализуется
  без нового ADR.

## Текущий статус

- **Phase 0 (2026-11-27):** контракт, архитектура, ADR, OpenAPI,
  JSON Schema, manifest — зафиксированы.
- **Phase 1 (2026-11-29):** топики синхронизированы, compose поднимает
  core + три BFF, реализован `bff-kit`, манифесты заполнены, CI расширен
  на workspace и e2e.
- **Phase 2–6:** read API, checkout, seller/courier endpoints,
  delivery, три BFF, SSE через in-memory `OrderStatusHub`, seed/demo.
- **Phase 7 (2026-12-06, в работе):** верификация и демо-готовность —
  e2e/contract/CI/demo, as-built `architecture.md` §8/§12 и ADR-0012.
  Статусы AC-17/18/19 и Definition of Done — в `mvp-scope.md`.
