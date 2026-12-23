---
id: 0161
title: Удалить недостижимые ветви валидации в make_not_blank_validator и text_rules.is_blank
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-010]
---

# 0161. Удалить недостижимые ветви валидации в `make_not_blank_validator` и `text_rules.is_blank`

## Цель

Убрать мёртвые ветви в конвейере валидации (`src/api/schemas/base.py:113-114` и `src/api/text_rules.py:152-155`), оставив один реальный и прозрачный порядок проверок.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-010`.

1. В `src/api/schemas/base.py:113-114` внутри `make_not_blank_validator._validate` выполняется `if not is_valid_text(value): raise ValueError("must be valid Unicode text")`. По проверке E1 в Pydantic 2.14.4 модельный `@field_validator("*", mode="before")` (`_StrictInputModel._validate_input_invariants`, строка 290) всегда срабатывает раньше полевого `BeforeValidator` и уже отклоняет невалидный UTF-8/NUL. Все модели с `make_not_blank_validator` наследуют `_StrictInputModel`, поэтому строки 113–114 недостижимы.
2. В `src/api/text_rules.py:152-155` функция `is_blank` содержит ветви `if isinstance(value, dict): return not value` и `if not isinstance(value, str): return False`, хотя единственный вызывающий `is_blank` во всём репозитории — `src/api/schemas/base.py:117`, где на строке 111 уже отсечены все не-`str`, а пустой `dict` проверяется напрямую в `make_json_object_validator` (`base.py:182`).

## Инварианты

Порядок, коды (`422`), `pointer` и `detail` всех ошибок валидации для невалидного UTF-8, NUL, пустых/пробельных строк и пустых JSON-объектов остаются полностью идентичными.

## Первопричина

Остатки рефакторинга `0090`/`0102` после переноса инвариантов текста в `_StrictInputModel` и `make_json_object_validator`.

## Область изменений

- `src/api/text_rules.py` (`is_blank(value: str) -> bool`).
- `src/api/schemas/base.py` (`make_not_blank_validator`).
- Сверка вызовов по `src/` и `tests/`.

## Ограничения

Не менять внешнее поведение валидации, `server/openapi.json` и существующие тесты.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-010). `text_rules.is_blank` типизирована строго под `str` и не содержит мёртвых веток для `dict` и не-`str`.
- [ ] AC-02 (AUD-20261221-0456784-010). Из `make_not_blank_validator` удалён недостижимый дубль проверки `is_valid_text` (с комментарием со ссылкой на `_StrictInputModel._validate_input_invariants`), а все негативные тесты NUL/суррогатов/пробельных строк в `src/api/tests/` и `tests/routes/` проходят без изменений.

## Проверочные сценарии

- AC-01. Проверить `grep -rn "is_blank" src/ tests/` и `mypy --strict` в `make verify`.
- AC-02. Проверить `test_base_invariants.py`, `test_native_pydantic_validation.py`, `test_shared.py` и полный `make test`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Статус** — Отменена (`WontFix`) по решению пользователя (`2026-12-23`, ветка `issue-0158-wire-os-image-build-arg`).
- **Что сделано** — задача снята с `issues/ROADMAP.md` и перенесена в `issues/done/` без реализации.
