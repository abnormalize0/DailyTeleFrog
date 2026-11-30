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

## Итог

- **Ветка:** `issue-0048-e2e-requests-timeouts`
- **Что сделано:**
  - В `tests/helpers.py` добавлена константа `REQUEST_TIMEOUT_S = 10`, и `timeout=REQUEST_TIMEOUT_S` передан во все `305` вызовов `requests.*` в `22` файлах под `tests/`.
  - В `quality/guard_checks.py` исправлено ложное срабатывание `check_mock_theater` на `requests.patch(...)` (проверка `*.patch(...)` ограничена `mock`, `mocker`, `unittest.mock` и их алиасами, включая `import unittest as u`), добавлен регрессионный тест `test_guard_allows_requests_patch_and_blocks_mock_patch` в `quality/tests/test_quality_scripts.py`.
  - Обновлены `quality/quality_baseline.json` (`ruff`: `400` → `86`, `S113`: `305` → `0`) и `QUALITY_DEBT.md`.
- **Причины и решения:**
  - Выбран единый таймаут `REQUEST_TIMEOUT_S = 10` (вровень с `SERVER_STOP_TIMEOUT_S = 10` и с запасом под `SLEEP(0.6)` в `tests/routes/test_concurrency.py`).
  - Исправление `quality/guard_checks.py` понадобилось, потому что `_is_mock_call` ранее считала любой вызов `*.patch(...)` моком из `unittest.mock` и блокировала существующие тесты с `requests.patch(...)`.
