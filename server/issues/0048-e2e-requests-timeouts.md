---
id: 0048
title: Добавить таймауты в HTTP-запросы e2e-тестов (ruff S113)
areas: [tests, quality]
date: 2026-11-30
---

# 0048. Добавить таймауты в HTTP-запросы e2e-тестов (`ruff S113`)

## Задача
Добавить явный параметр `timeout=` во все вызовы `requests.*` в e2e-тестах и тестовых хелперах, чтобы исключить бесконечное зависание тестового прогона при сбое сервера или блокировке соединения.

## Что известно
- По `quality/quality_baseline.json` в `22` файлах под `tests/` зафиксировано `305` предупреждений `ruff S113` (`Probable use of requests call without timeout`).
- Поскольку изменение затрагивает существующие файлы в `tests/` (защищённые `quality/guard.py`), перед началом правок нужно явное согласование с пользователем (`ALLOW_TEST_CHANGES_PATHS="..." make verify`).

## Готово, когда
- Все вызовы `requests.*` в `tests/` используют явный `timeout=` (или централизованный разумный таймаут из `tests/helpers.py`).
- Предупреждений `ruff S113` в проекте `0`.
- Обновлены `quality/quality_baseline.json` и `QUALITY_DEBT.md`, `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS` / `ALLOW_PROTECTED_PATHS`) и полный `make test` проходят.
