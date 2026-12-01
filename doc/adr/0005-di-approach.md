# ADR-0005: Dependency injection — plain factory functions

**Status:** Accepted — 2026-10-20
**Completed:** 2026-11-27 (дописаны Consequences и актуальные ссылки)

## Context

Модульный монолит, все модули в одном процессе. Нужен DI для: репозиториев
(зависят от `AsyncSession`), UnitOfWork, producer/consumer, outbox relay,
командных хендлеров. Хочется минимум магии и прозрачное тестирование
(подмена в тестах).

## Decision

**Ручной composition root** в точках входа (`core/src/main.py`, entrypoint
консьюмера) + набор `build_*()` фабричных функций. Никаких DI-фреймворков.

Фактическая точка сборки — `core/src/container.py`:

```python
def build_container(
    settings: Settings,
    *,
    sink: NotificationSink | None = None,
) -> Container:
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    producer = KafkaProducer.from_settings(settings)
    ...
    return Container(...)
```

Для тестов достаточно передать другой `sink`/фабрику в `build_container` или
собрать `Container` вручную — без глобального реестра и monkey-patching.

## Alternatives considered

| Вариант | Почему нет |
|---|---|
| `dependency-injector` / `punq` | Магия, лишняя зависимость, сложнее отлаживать |
| Глобальные синглтоны | Скрытые зависимости, боль в тестах |
| FastAPI `Depends` для всего | Работает только в HTTP-слое, не покрывает консьюмеры/relay |

## Consequences

+ Явные зависимости, легко читать и тестировать
+ Нет внешнего DI-фреймворка
+ Один composition root на процесс
- Больше boilerplate при росте числа модулей
- Фабрики нужно поддерживать вручную; при разрастании — сгруппировать по модулям
  (`modules/<name>/infrastructure/factories.py`) и вызывать из `container.py`

## Related

- `core/src/container.py`
- ADR-0006 (orders aggregate)
- `core/src/main.py`
