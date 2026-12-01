---
id: 0058
title: Эскалировать открытые записи REJECT_LOG.md в детерминированные проверки
areas: [api, tests, quality]
date: 2026-12-01
---

# 0058. Эскалировать открытые записи REJECT_LOG.md в детерминированные проверки

## Задача
Пройтись по всем записям со статусом `open` в `REJECT_LOG.md`, закрыть те из них, которые адекватно формализуются детерминированными проверками (включая поглощение задачи [0057](0057-escalate-contract-schema-mismatch.md)), перевести закрытые записи в `escalated -> ...` и явно зафиксировать, какие записи нельзя закрыть детерминированными проверками и почему.

## Анализ `open`-записей `REJECT_LOG.md`
1. **Строки 17–18 (`contract-schema-mismatch`, 2× `open`, из `0056`, покрывают тикет `0057`):**
   - Можно закрыть детерминированными проверками в `src/api/tests/test_openapi.py`:
     - проверка существования всех `schemas.<Name>` в докстрингах `src/api/routes/*.py`;
     - проверка nullable-согласованности `AuthorPreview` и `UserMeDataResponse` (и их OpenAPI-схем) с колонками `scheme.User`;
     - AST-проверка отсутствия `model_dump(..., exclude_none=True)` в `src/api/routes/*.py`;
     - проверка детерминированной сортировки заголовков `ErrorType` в `openapi._build_error_responses`.
   - Переводим обе записи в `escalated -> ...`.
2. **Строка 19 (`other`, `quality-stabilization`, 1× `open`):**
   - Уже закрыто кодом в `quality/guard.py`, `quality/guard_git.py` и тестом `quality/tests/test_quality_scripts.py::test_guard_dot_paths_rename_bypass_and_baseline_zero_growth` (запускается в `make verify`).
   - Переводим запись в `escalated -> ...`.
3. **Строка 21 (`scope-creep`, `0049`, 1× `open`):**
   - Адекватно закрыть детерминированной проверкой нельзя: `pyproject.toml` уже защищён `quality/guard.py`, а оценка, выходит ли правка `per-file-ignores` за смысловой скоуп конкретной задачи (вместо фиксации в `quality_baseline.json`), является семантической и не формализуется без ложных срабатываний. Остаётся `open`.
4. **Строка 22 (`adr-mismatch`, `0055`, 1× `open`):**
   - Кодовые части (импорт `from . import api` в `src/tests/test_log.py` и контракт `import-linter` в `pyproject.toml`) уже закрыты, но смысловая синхронизация текста ADR (`decisions/0004`, `decisions/0020`) при переносе сущностей между существующими модулями не поддаётся надёжной детерминированной проверке. Остаётся `open`.

## Готово, когда
- Все 4 новые детерминированные проверки (с негативными кейсами) добавлены в `src/api/tests/test_openapi.py`.
- Строки 17, 18, 19 в `REJECT_LOG.md` переведены в `escalated -> ...` (с `ALLOW_PROTECTED_PATHS=server/REJECT_LOG.md`).
- Записи `scope-creep` (строка 21) и `adr-mismatch` (строка 22) обоснованы пользователю в чате.
- `make verify` и полный `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0058-escalate-open-reject-log-checks`
- **Что сделано:**
  - В `src/api/tests/test_openapi.py` добавлены 4 детерминированные проверки с негативными кейсами: `test_route_docstring_schema_refs_exist` (проверка `schemas.<Name>` по `schemas.__all__`), `test_user_response_schemas_match_db_nullable` (проверка nullable-согласованности с БД и отсутствия `null`/`default: null` у всех `ApiResponseModel`, включая вложенные `$defs`), `test_routes_do_not_use_exclude_none` (AST-проверка `model_dump`/`model_dump_json` в `src/api/`) и `test_openapi_error_titles_are_sorted_deterministically` (`_format_error_titles` и `_build_error_responses`).
  - В `src/api/openapi.py` выделены `_normalize_schema_properties` и `_format_error_titles`; нормализация теперь применяется и к вложенным схемам из `$defs`, перенесённым в `components/schemas`, что исправило ложные `null`/`default: null` у `CommentTreeNodeResponse.author_username` и `text` в `openapi.json`.
  - В `REJECT_LOG.md` переведены в `escalated -> ...` строки 17, 18 и 19; строки 21 (`scope-creep`) и 22 (`adr-mismatch`) оставлены `open` с обоснованием неформализуемости; строка 23 (`weak-tests`, от текущего `REJECT`) зафиксирована и исправлена.
- **Причины и решения:** для детерминированной проверки сортировки `ErrorType` без зависимости от `PYTHONHASHSEED` выделен чистый хелпер `_format_error_titles`; при проверке ссылок в докстрингах используется `schemas.__all__`, чтобы не пропускать подмодули.

