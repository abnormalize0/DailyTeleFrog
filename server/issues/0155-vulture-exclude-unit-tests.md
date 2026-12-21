---
id: 0155
title: Исключить unit-тесты из сканирования vulture и добавить @field_validator
areas: [quality, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-008]
---

# 0155. Исключить unit-тесты из сканирования `vulture` и добавить `@field_validator`

## Цель

Убрать ложное «оживление» мёртвого продакшн-кода ссылками из `src/**/tests/` в `vulture` и корректно учитывать декоратор `@field_validator` Pydantic v2 в `pyproject.toml`.

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-008`.

`quality/quality_checks.py:194-205`, `pyproject.toml:150-159`.
1. `collect_vulture_findings` передаёт в `vulture` весь каталог `src`, включая `src/tests/`, `src/api/tests/`, `src/db/tests/` и `src/conftest.py`. Любая неиспользуемая в продакшн-коде функция, у которой остался unit-тест, считается живой (первопричина `AUD-017` из аудита `0120`).
2. В `pyproject.toml:152` `ignore_decorators` содержит `@model_validator`, но не содержит `@field_validator`. При сканировании только prod-файлов `vulture` падает на `_validate_input_invariants` и `_validate_plain_dict_unicode`, которые сейчас проходят `make verify` только благодаря прямым обращениям в `src/api/tests/test_native_pydantic_validation.py:171-172`.

## Инварианты

`make verify` (`vulture`) выявляет неиспользуемые продакшн-символы независимо от наличия ссылок на них в `src/**/tests/`, при этом валидаторы Pydantic (`@field_validator`, `@model_validator`) распознаются нативно без костылей.

## Первопричина

После переноса unit-тестов внутрь `src/` (ADR `0010`) в `collect_vulture_findings` не добавили исключение `*/tests/*` и `conftest.py`, а при переходе на Pydantic v2 (`0090`) забыли внести `@field_validator` в `ignore_decorators`.

## Область изменений

- `quality/quality_checks.py` (`collect_vulture_findings` — исключение `*/tests/*` и `conftest.py`).
- `pyproject.toml` (`[tool.vulture]` `ignore_decorators` с `"@field_validator"`).
- `quality/vulture_whitelist.py` (минимальный явный whitelist для полей response-схем / атрибутов фреймворка с комментариями, зачем каждый символ нужен).
- `quality/tests/test_quality_scripts.py` (тест на выявление мёртвой prod-функции при наличии её вызова в `src/tests/test_*.py`).

## Ограничения

- Правка `quality/*` и `pyproject.toml` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Не понижать `--min-confidence 60` и не добавлять в `vulture_whitelist.py` реально мёртвый код.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-008). `collect_vulture_findings` не сканирует `src/**/tests/` и `src/conftest.py`; prod-функция, вызываемая только из unit-теста, гарантированно фиксируется `vulture`.
- [ ] AC-02 (AUD-20261221-0456784-008). В `pyproject.toml` добавлен `"@field_validator"` в `ignore_decorators`, `quality/vulture_whitelist.py` содержит только обоснованные фреймворк/схемные символы, `make verify` проходит с `0` находок.

## Проверочные сценарии

- AC-01. Unit-тест в `quality/tests/test_quality_scripts.py`: на временном дереве `src/mod.py` (неиспользуемая `def orphan()`) + `src/tests/test_mod.py` (`orphan()`) запуск `collect_vulture_findings` возвращает нарушение для `orphan`.
- AC-02. Запуск `make verify` (с `ALLOW_PROTECTED_PATHS`) и `make audit-prep` подтверждает `vulture: OK (0 находок)` без ложных срабатываний на `@field_validator`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make audit-prep`.
