---
id: 0052
title: Привести unit- и e2e-тесты к mypy --strict
areas: [tests, quality]
date: 2026-11-30
---

# 0052. Привести unit- и e2e-тесты к `mypy --strict`

## Задача
Устранить все ошибки строгой типизации `mypy --strict` в unit-тестах (`src/**/tests/`, `src/conftest.py`) и e2e-тестах (`tests/`), добавив аннотации аргументов, возвращаемых значений и фикстур без ослабления логики проверок.

## Что известно
- На момент фиксации baseline в тестах зафиксировано `334` ошибки `mypy --strict`.
- Так как правка затрагивает существующие тестовые файлы (защищённые `quality/guard.py`), перед началом работы необходимо явное согласование с пользователем (`ALLOW_TEST_CHANGES_PATHS="..."` / `ALLOW_PROTECTED_PATHS="..."` для `make verify`).
- Менять утверждения (`assert`) и логику проверок существующих тестов запрещено — добавляются только type hints.

## Готово, когда
- `mypy` в режиме `strict = true` не выдаёт ошибок в `src/**/tests/`, `src/conftest.py` и `tests/`.
- Новые директивы `# type: ignore` не добавлены, все существующие проверки в тестах сохранены без изменений.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS` / `ALLOW_PROTECTED_PATHS`) и полный `make test` проходят.
