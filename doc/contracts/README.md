# Контракты PythonEE

Контракты — источник истины для BFF, ядра и Kafka-сообщений.
Изменение контракта без обновления этого каталога и ADR запрещено.

## Состав

| Файл | Что описывает |
|---|---|
| [`bff-openapi.yaml`](./bff-openapi.yaml) | Публичный OpenAPI трёх BFF (customer/seller/courier) |
| [`core-read-api.md`](./core-read-api.md) | Внутренний read-only HTTP API ядра |
| [`topics.md`](./topics.md) | Каталог Kafka-топиков, ключей, consumer groups |
| [`manifest.md`](./manifest.md) | Client manifest: поля, capability naming, примеры |
| [`manifest.schema.json`](./manifest.schema.json) | JSON Schema для `client-manifest.yaml` |
| [`events/README.md`](./events/README.md) | Каталог команд/событий и правила |
| [`events/envelope.schema.json`](./events/envelope.schema.json) | Общий конверт |
| [`events/common.schema.json`](./events/common.schema.json) | Money, Address, Recipient, статусы |
| `events/*.schema.json` | Payload-схемы конкретных сообщений |

## Правила изменения

1. Обновить схему/OpenAPI.
2. Обновить `topics.md`, если меняется топик/ключ/версия.
3. Обновить `mvp-scope.md`/`architecture.md`, если меняется поведение.
4. Добавить/обновить ADR, если решение архитектурное.
5. Обновить contract-тесты (Phase 1).
6. Ломающее изменение — только через новый `.v2`-топик и период
   параллельной поддержки.

## Валидация

- JSON Schema 2020-12.
- OpenAPI 3.1.
- YAML-манифесты — по `manifest.schema.json`.
- CI (Phase 1): `check-jsonschema`, `spectral`/`redocly` для OpenAPI,
  `asyncapi` — future.

## Статус

Phase 0 (2026-11-27): контракты зафиксированы. Реализация — Phase 1–7
(см. `doc/mvp-scope.md` §7).
