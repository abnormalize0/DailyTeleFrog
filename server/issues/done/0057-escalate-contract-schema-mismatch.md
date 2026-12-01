---
id: 0057
title: Эскалировать contract-schema-mismatch в детерминированные проверки test_openapi.py
areas: [api, tests]
date: 2026-11-30
---

# 0057. Эскалировать contract-schema-mismatch в детерминированные проверки test_openapi.py

## Проблема
В `REJECT_LOG.md` накопились 2 `open`-записи с классом ошибки `contract-schema-mismatch` (обе по итогам задачи [0056](0056-contract-first-openapi.md)): ревью выявляло расхождения между Pydantic-схемами/OpenAPI, nullable-колонками БД (`scheme.User.avatar`, `scheme.User.description`) и ссылками `schemas.<Name>` в докстрингах роутов.

По правилу эскалации `REJECT_LOG.md` класс ошибки с двумя записями подлежит обязательной эскалации в детерминированную проверку.

## Желаемое поведение
- Добавить в `src/api/tests/test_openapi.py` (запускается в `make verify` и `make test-unit`) две детерминированные проверки:
  1. Сверка, что все упоминаемые в докстрингах `src/api/routes/*.py` идентификаторы вида `schemas.<Name>` реально существуют в `src.api.schemas`.
  2. Проверка, что `AuthorPreview` и `UserMeDataResponse` сохраняют nullable-согласованность с колонками SQLAlchemy-модели `scheme.User` (включая `User.avatar` и `User.description`).
- После внедрения проверок перевести обе `open`-записи `contract-schema-mismatch` в `REJECT_LOG.md` в статус `escalated -> ...` (с согласованным `ALLOW_PROTECTED_PATHS=server/REJECT_LOG.md`).

## Готово, когда
- Обе детерминированные проверки добавлены в `src/api/tests/test_openapi.py`.
- Обе записи `contract-schema-mismatch` в `REJECT_LOG.md` переведены в `escalated`.
- `make verify` и `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0058-escalate-open-reject-log-checks` (выполнено в рамках [0058](0058-escalate-open-reject-log-checks.md))
- **Что сделано:** добавлены проверки `test_route_docstring_schema_refs_exist`, `test_user_response_schemas_match_db_nullable`, `test_routes_do_not_use_exclude_none` и `test_openapi_error_titles_are_sorted_deterministically` в `src/api/tests/test_openapi.py`, исправлена нормализация `$defs` в `src/api/openapi.py` и `openapi.json`, обе записи `contract-schema-mismatch` в `REJECT_LOG.md` переведены в `escalated`.
- **Причины и решения:** объединено с общей задачей эскалации открытых записей `REJECT_LOG.md` (`0058`).

