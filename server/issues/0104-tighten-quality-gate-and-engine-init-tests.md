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
