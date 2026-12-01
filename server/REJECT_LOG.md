# Журнал `REJECT` и эскалации ошибок (`server/`)

Правило эскалации: **если один и тот же `Класс ошибки` фиксируется со статусом `open` 2+ раза, его обязательно нужно эскалировать в детерминированную проверку** (`ruff`, `quality/guard.py`, контрактный тест или ограничение схемы MySQL; проверяется в `audit_prep.py` и периодическом аудите).

Закрытый список допустимых классов ошибок: `db-concurrency`, `error-contract`, `breaking-api`, `scope-creep`, `weak-tests`, `adr-mismatch`, `security`, `other`.

Файл защищён от удаления и правки существующих строк через `quality/guard.py` (разрешено только дописывание новых строк). Для обновления статуса `open` -> `escalated -> <правило>` используй `ALLOW_PROTECTED_PATHS=server/REJECT_LOG.md`.

| Дата | Ветка/Задача | Класс ошибки | Суть замечания (1 предложение) | Статус эскалации |
|---|---|---|---|---|
| 2026-11-30 | token-opt-and-escalation | `ast-mock-bypass` | `check_mock_theater` не распознавал `patch.object`/`patch.dict`, `target=`/`a.b.c` и алиасы импорта `patch as p` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `staged-only-bypass` | `check_reject_log_append_only` не проверял staged-версию в индексе (`:{git_path}`) при `base_ref=None` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `silent-fallback-missing-tests` | `_collect_c901_functions` тихо возвращал `[]` при сбое `ruff`, и `audit_prep.py` не был покрыт unit-тестами | escalated -> исправлено в `audit_prep.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `ast-mock-bypass` | `check_mock_theater` не ловил относительные импорты `src/` и `patch.multiple(...)` | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `staged-only-bypass` | `check_mock_theater`/`_check_new_test_skips`/новые файлы не читали staged-версию `:{git_path}` | escalated -> исправлено в `guard_checks.py`/`guard.py` + тест |
| 2026-11-30 | token-opt-and-escalation | `audit-prep-ast-docstring-and-backticks` | Поиск дублей не отбрасывал docstring, а `_collect_reject_summary` не чистил бэктики | escalated -> исправлено в `audit_prep.py` + тест |
| 2026-11-30 | issue-0056-contract-first-openapi | `contract-schema-mismatch` | Pydantic-схемы `AuthorPreview`/`UsersMePatchRequest`/`ArticlesGetQuery`/`GET /openapi.json`, `exclude_none` и докстринги разошлись с БД и OpenAPI-контрактом | open |
| 2026-11-30 | issue-0056-contract-first-openapi | `contract-schema-mismatch` | Поля ответов с `| None = None` без `nullable`, `SKILL.md` (`exclude_none`), несуществующие `schemas.*` в докстрингах роутов и сортировка `ErrorType` в `openapi.py` | open |
| 2026-11-30 | quality-stabilization | `other` | `guard.py` пропускал моки/skip при rename (`R`) под `ALLOW_TEST_CHANGES_PATHS`, не проверял zero-growth `quality_baseline.json`, а `guard_git.py` резал точку у dot-путей через `lstrip("./")` | open |
| 2026-11-30 | issue-0048-e2e-requests-timeouts | `other` | `_collect_aliases` в `quality/guard_checks.py` не учитывал `import unittest as u` для `u.mock.patch(...)`, а тест `test_guard_allows_requests_patch_and_blocks_mock_patch` не покрывал этот алиас | escalated -> исправлено в `guard_checks.py` + тест |
| 2026-11-30 | issue-0049-cleanup-ruff-style-and-security-debt | `scope-creep` | Добавление `"src/log.py" = ["BLE001"]` в `per-file-ignores` вышло за скоуп `0049` и отключило проверку `BLE001` для всего файла `src/log.py` вместо фиксации `1` нарушения в `quality_baseline.json` | open |
| 2026-12-01 | issue-0055-decouple-log-from-api-and-flask | `adr-mismatch` | Не синхронизированы ADR `0020` и `0004` при переносе HTTP-декораторов из `src/log.py` в `src/api/decorators.py`, ослаблен контракт `import-linter` для `src.config`/`src.request_status` и AST-тест пропускал `from . import api` | open |
