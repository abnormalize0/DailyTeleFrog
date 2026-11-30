---
id: 0050
title: Снизить цикломатическую сложность функций (ruff C901 > 10)
areas: [api, db, tests, quality]
date: 2026-11-30
---

# 0050. Снизить цикломатическую сложность функций (`ruff C901 > 10`)

## Задача
Декомпозировать функции в `src/` и `tests/`, превышающие порог цикломатической сложности `max-complexity = 10` (`ruff C901`), разбив их на небольшие одноцелевые хелперы без изменения поведения.

## Что известно
По `quality/quality_baseline.json` в проекте `5` функций с `C901 > 10`:
- `src/api/shared.py` — `2` функции;
- `src/db/article.py` — `1` функция *(целесообразно выполнять после задач Этапа 4 [`0022`–`0025`], чтобы не рефакторить код дважды)*;
- `src/request_status.py` — `1` функция;
- `tests/helpers.py` — `1` функция *(правка `tests/helpers.py` требует согласования с пользователем для `quality/guard.py`)*.

## Готово, когда
- Все `5` нарушений `ruff C901` устранены, каждая затронутая функция укладывается в сложность `<= 10` и сохраняет докстринги `Args:`/`Returns:`.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` и полный `make test` проходят.

## Итог

- **Ветка:** `issue-0050-reduce-cyclomatic-complexity`
- **Что сделано:**
  - Декомпозирована `src/db/article.py::pages_get`: хелперы `rating_expression`, `apply_exclude_filters`, `apply_include_filters`, `apply_subscription_filter` и `apply_sort_and_bounds` вынесены в новый модуль `src/db/article_feed.py` (0 ошибок `mypy --strict`, размер `src/db/article.py` уменьшен с 706 до 579 строк); `src.db.article_feed` включён в `forbidden_modules` контракта `import-linter` в `pyproject.toml`.
  - Декомпозирована `src/request_status.py::Status.__init__`: выделены `_validate_error_item`, `_validate_invalid_parameters_errors`, `_validate_error_status`.
  - Декомпозирована `tests/helpers.py::check_endpoint_structure`: выделены `_check_field_type_and_length`, `_check_field_patterns_and_items`, `_check_field_text_and_presence`.
  - Обновлены `quality/quality_baseline.json` (все нарушения `ruff C901` устранены, `type-arg` в `src/db/article.py` снижен с 6 до 5) и `QUALITY_DEBT.md`.
- **Причины и решения:**
  - В отличие от остальных файлов, `src/db/article.py` находился на потолке размера в baseline (`706` строк), поэтому хелперы фильтрации и сортировки ленты вынесены в `src/db/article_feed.py`, а не добавлены внутрь `article.py`.
  - Для новых хелперов в `tests/helpers.py` использован `dict[str, object]` с `isinstance`/`str`-сужением вместо `Any`, чтобы не увеличивать счётчик `explicit-any` в `quality/quality_baseline.json`.
