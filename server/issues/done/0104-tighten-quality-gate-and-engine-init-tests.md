---
id: 0104
title: Подтянуть Quality Gate (mypy quality, import-linter, audit_prep) и тестовую гигиену
areas: [infra, tests]
date: 2026-12-11
---

# 0104. Подтянуть Quality Gate (`mypy quality`, `import-linter`, `audit_prep`) и тестовую гигиену

## Задача
Закрыть выявленные аудитом пробелы в конфигурации Quality Gate (`pyproject.toml`, `quality/`) и мелкие дефекты изоляции юнит-тестов (без добавления новых самописных AST-чекеров, в соответствии с `decisions/0019` §1.1.4).

## Что известно
- `quality/quality_checks.py::collect_mypy_findings` (строка 140) запускает `mypy src start.py` и не проверяет `quality/`, хотя `pyproject.toml:54` задаёт `mypy_path = "quality"` и `quality/` уже проходит `mypy --strict` с 0 ошибок (запуск `mypy quality` отдельным вызовом безопасен).
- `pyproject.toml` (строки 101–117): контракт `import-linter` «DB scheme stays isolated from queries and upper layers» не включает новые модули `src.db.health` и `src.db.init_db` в `forbidden_modules`.
- `pyproject.toml` (строка 146): `[tool.vulture]` `ignore_decorators` всё ещё содержит удалённый `"@info.route"`.
- `quality/audit_prep.py` (строки 28–39, 123): `gunicorn` отсутствует в `REQUIREMENTS_ALLOWLIST` (ложное срабатывание при каждом `make audit-prep`), а `deployment/requirements-test.txt` не проверяется; в `quality/quality_checks.py:183-184` `vulture` сканирует `quality/vulture_whitelist.py` дважды; в `Makefile:118` осталось упоминание удалённых «лимитов».
- `src/api/tests/test_engine_init.py` (строки 17–49): фикстура `api_shared` не вызывает `.dispose()` на созданном тестом `Engine` (утечка пула соединений), а тесты читают `os.environ["MVP_DB_URL_TEST"]` без фикстуры `db_engine` (падают с `KeyError` при одиночном запуске).
- `src/api/tests/test_cors.py` (строки 37–53, 112): сбрасывает `shared.configure_cors(None)` вместо восстановления предыдущего состояния; `tests/routes/test_health.py:12` и `test_openapi.py:18` хардкодят `timeout=5` вместо `REQUEST_TIMEOUT_S`.
- Правки `pyproject.toml`, `quality/*`, `Makefile` и существующих тестов требуют согласования `ALLOW_PROTECTED_PATHS` и `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- `quality_gate.py` проверяет `mypy quality` отдельным прогоном (0 ошибок).
- В `pyproject.toml` обновлены `import-linter` (`src.db.health`, `src.db.init_db`) и убран `@info.route`; в `audit_prep.py` добавлен `gunicorn` в allowlist и включён `requirements-test.txt`; убрано двойное сканирование whitelist и устаревшее упоминание «лимитов» в `Makefile`.
- В `test_engine_init.py` исправлена утечка `Engine` и зависимость от `.env`; поправлены таймауты в `test_health.py`/`test_openapi.py` и восстановление CORS в `test_cors.py`.
- `make verify` (с согласованными белыми списками) и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0104-tighten-quality-gate-and-engine-init-tests`
- **Что сделано:**
  - В `quality/quality_checks.py` добавлен отдельный прогон `mypy quality` в `collect_mypy_findings` и убран дублирующий аргумент `quality/vulture_whitelist.py` в `collect_vulture_findings`.
  - В `pyproject.toml` добавлены `src.db.health` и `src.db.init_db` в `forbidden_modules` контракта `import-linter` для `src.db.scheme` и удалён `@info.route` из `[tool.vulture].ignore_decorators`.
  - В `quality/audit_prep.py` добавлен `gunicorn` в `REQUIREMENTS_ALLOWLIST` и включён `deployment/requirements-test.txt` в `_collect_unused_requirements`; в `Makefile` обновлено описание цели `verify` (убрано устаревшее упоминание «лимиты»).
  - В `quality/tests/test_quality_scripts.py` добавлены 3 юнит-теста на новый прогон `mypy quality`, отсутствие дубля whitelist в `vulture` и проверку `requirements-test.txt` / `gunicorn`.
  - В `src/api/tests/test_engine_init.py` фикстура `api_shared` освобождает созданный тестом `Engine` через `.dispose()` в `finally`, а тесты с `MVP_DB_URL_TEST` запрашивают фикстуру `db_engine`.
  - В `src/api/tests/test_cors.py` добавлена фикстура `restore_cors` для восстановления прежнего состояния CORS (`_cors_after_request` и `cors`), а `test_default_app_cors_is_fail_closed` явно выставляет `configure_cors(None)` на время теста.
  - В `tests/routes/test_health.py` и `tests/routes/test_openapi.py` хардкод `timeout=5` заменён на `REQUEST_TIMEOUT_S`.
- **Причины и решения:**
  - `mypy quality` запускается отдельным вызовом, так как `mypy_path = "quality"` в `pyproject.toml` делает `quality/` корнем поиска модулей и совместный прогон с `src/` может конфликтовать по именам.
  - В `test_engine_init.py` аннотация `created: Engine | None = shared._engine` в `finally` нужна, чтобы `mypy` с `warn_unreachable = true` не считал ветку `.dispose()` недостижимой после предварительного присваивания `shared._engine = None` до `yield`.
  - Фикстура `db_engine` подключена только к тестам, которым нужен `MVP_DB_URL_TEST`, чтобы тесты без БД (`test_get_session_without_init_db_fails`, `test_init_db_rejects_invalid_url`) не инициировали подключение к MySQL.
