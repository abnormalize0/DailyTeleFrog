---
id: 0078
title: Распространить guard.py на все вспомогательные модули в tests/ и исключить src/conftest.py из src
areas: [quality, tests]
date: 2026-12-02
---

# 0078. Распространить `guard.py` на все вспомогательные модули в `tests/` и исключить `src/conftest.py` из `src`

## Проблема
1. В `quality/guard.py:44-52` (`TEST_FILE_RE`, `TEST_INFRA_EXACT`, `is_existing_test_file`) проверки `check_mock_theater` и запрета `skip`/`xfail` запускаются только для `test_*.py` и 4 жёстко перечисленных файлов (`src/conftest.py`, `src/tests/helpers.py`, `tests/conftest.py`, `tests/helpers.py`). Любой новый вспомогательный `.py`-файл внутри `tests/` или `src/**/tests/` (например, `tests/routes/utils.py`) полностью обходит проверки `guard.py`, хотя `quality/weak_test_checks.py:14-30` обходит все `*.py` в этих каталогах.
2. `iter_source_files(include_tests=False)` (`quality/quality_checks.py:223-225`) и `find_import_cycles()` (`quality/cycle_check.py:129-134`) исключают директории `tests/`, но не исключают `src/conftest.py`.

## Что нужно сделать
1. Распространить `is_existing_test_file` / проверки `check_mock_theater` и `_check_new_test_skips` в `quality/guard.py` на все `*.py` внутри `tests/` и `src/**/tests/`.
2. Исключить `src/conftest.py` из выборки производственных файлов в `quality/quality_checks.py` и `quality/cycle_check.py`.
3. Покрыть изменения unit-тестами в `quality/tests/` (с согласованием `ALLOW_PROTECTED_PATHS` для `quality/*`).

## Готово, когда
- Любой `.py`-модуль в `tests/` и `src/**/tests/` проверяется `guard.py` на моки и `skip`/`xfail`.
- `src/conftest.py` не учитывается как производственный код в `quality_checks.py` и `cycle_check.py`.
- `make verify` проходит без ошибок.

## Итог

- **Ветка:** `issue-0078-guard-all-test-helper-modules`
- **Что сделано:**
  - В `quality/guard.py` заменены `TEST_FILE_RE` и `TEST_INFRA_EXACT` на обобщённые паттерны `TEST_FILE_RE` (все `*.py` внутри `tests/` и `src/**/tests/`) и `CONFTEST_RE` (`conftest.py` внутри `src/` и в корне `server/`, исключая `quality/tests/`).
  - В `quality/quality_checks.py` (`iter_source_files(include_tests=False)`) и `quality/cycle_check.py` (`find_import_cycles()`) исключён `conftest.py` из выборки производственного кода.
  - В `quality/tests/test_quality_scripts.py` добавлены unit-тесты `test_guard_checks_all_test_helper_modules` и `test_src_conftest_excluded_from_prod_checks_and_cycles`.
- **Причины и решения:** Жёсткий список из 4 файлов в `guard.py` позволял новым вспомогательным модулям в `tests/` и `src/**/tests/` обходить проверки на моки, `skip`/`xfail` и правки существующих хелперов, а `src/conftest.py` учитывался в лимитах размера и проверке циклов как производственный модуль. `quality/tests/` намеренно не включён в `TEST_FILE_RE`, так как тесты самого Quality Gate используют `monkeypatch` и строковые фикстуры для проверки правил.
