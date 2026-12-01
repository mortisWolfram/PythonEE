# ADR-0001: Monorepo

**Status:** Accepted — 2026-10-20

## Context

Небольшая команда, ядро и три клиента разделяют контракты
(Kafka-схемы, client manifest). Раздельные репозитории создают боль
с синхронизацией версий схем и атомарными изменениями.

## Decision

Монорепо с uv workspace. Все сервисы — отдельные Python-пакеты
в одном репозитории.

Структура:

```
core/                 # модульный монолит
clients/*-bff/        # клиентские BFF
packages/bff-kit/     # общая библиотека BFF
packages/python-ee-common/
doc/                  # архитектура, ADR, контракты
infra/                # Kafka, топики, вспомогательные скрипты
```

## Consequences

+ Атомарные коммиты через границы сервисов
+ Единый CI, общие утилиты, единая версия Python
+ Легко менять контракты
- Размер репозитория растёт со временем
- Требуется настройка workspace (uv)

## Related

- ADR-0005 (DI approach)
- `pyproject.toml` (uv workspace)
