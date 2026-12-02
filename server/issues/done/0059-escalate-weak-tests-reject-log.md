---
id: 0059
title: Эскалировать открытые записи weak-tests из REJECT_LOG.md в детерминированные проверки
areas: [tests, quality]
date: 2026-12-01
---

# 0059. Эскалировать открытые записи `weak-tests` из `REJECT_LOG.md` в детерминированные проверки

## Проблема
В [REJECT_LOG.md](../REJECT_LOG.md) накопились 2 открытые записи класса `weak-tests` (по правилу журнала 2+ `open`-записи одного класса подлежат эскалации в детерминированную проверку):
1. **Строка 23 (`issue-0058-escalate-open-reject-log-checks`):** проверки в `src/api/tests/test_openapi.py` не покрывали вложенные `$defs` (`CommentTreeNodeResponse` с `null` в `openapi.json`) и зависели от `PYTHONHASHSEED` в тесте сортировки `ErrorType`.
2. **Строка 25 (`issue-0045-auth-concurrency-tests-hardening`):** `_wait_for_processlist` при `stop_when` молча возвращал `None`, из-за чего ранний выход первого потока в `_run_ordered_race` переводил тест гонки в последовательный режим; также в `test_auth_refresh_vs_revocation`/`test_auth_login_vs_revocation` оставался допуск `in (200, 401)`.

## Что нужно сделать
1. Проверить обе записи:
   - по строке 23 — убедиться, что покрытие вложенных `$defs` и детерминированная проверка сортировки `ErrorType` без `PYTHONHASHSEED` уже закреплены в `src/api/tests/test_openapi.py` (и при необходимости усилить проверку `PYTHONHASHSEED` / `$defs`);
   - по строке 25 — оценить, какие аспекты можно формализовать детерминированной проверкой (например, AST/линтер-проверка на запрет `in (200, 401)` или молчаливого возврата `None` в хелперах синхронизации тестов гонок), а какие являются семантическими для конкретного теста и не формализуются без ложных срабатываний.
2. Закрытые проверками записи перевести в `REJECT_LOG.md` из `open` в `escalated -> ...` (с согласованным `ALLOW_PROTECTED_PATHS=server/REJECT_LOG.md`), а для неформализуемых — явно зафиксировать обоснование.

## Готово, когда
- Проверены обе открытые записи `weak-tests` из `REJECT_LOG.md` и добавлены недостающие детерминированные проверки (или обоснована их неформализуемость).
- Закрытые записи в `REJECT_LOG.md` переведены в `escalated -> ...`.
- `make verify` и полный `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0059-escalate-weak-tests-reject-log`
- **Что сделано:**
  - В `quality/weak_test_checks.py` добавлена AST-проверка `collect_weak_test_findings` (подключена в `quality/quality_gate.py::check_strict_tools`), сканирующая `tests/**`, `src/**/tests/**` и `src/**/conftest.py` на неоднозначные проверки HTTP-статуса (`status_code in ...`, вложенные и симметричные `status_code == ... or ...`) и на явный/неявный возврат `None` (включая `Optional`, `| None`, строковые аннотации, `IfExp`, `async def`, `posonlyargs` и выход за конец тела без `return`/`raise`/`fail`) в хелперах `wait_for_*` / `_wait_for_*` с параметром `stop_when`.
  - В `quality/tests/test_quality_scripts.py` добавлены `test_collect_weak_test_findings` (позитивные и негативные кейсы, включая `tests/helpers.py`, `tests/conftest.py`, `src/tests/helpers.py`, `src/conftest.py`, `with`/`try-else`) и `test_openapi_spec_is_independent_of_hash_seed` (проверка `openapi._build_error_responses` для мульти-кода `401` и `openapi.render_openapi_json()` при `PYTHONHASHSEED` in `("0", "1", "42")`).
  - В `src/api/tests/test_openapi.py` добавлены `test_rewrite_defs_refs_normalizes_nested_defs` и `test_all_api_response_models_are_exported_and_normalized` (проверяет экспорт в `schemas.__all__` и присутствие в `components/schemas` всех подклассов `ApiResponseModel`).
  - В `REJECT_LOG.md` строки 23 и 25 переведены в `escalated -> ...`; замечание по первому `REJECT` зафиксировано в строке 26 (исправлено в коде, остаётся `open` до формального закрытия); проверка игнорирования возвращаемого результата `wait_for_*` вынесена в [0060](../0060-forbid-ignored-wait-helper-result.md).
- **Причины и решения:** AST-проверка вынесена в отдельный модуль `quality/weak_test_checks.py` для соблюдения лимита 400 строк на файл; проверка `PYTHONHASHSEED` размещена в `quality/tests/test_quality_scripts.py`, так как `src/api/tests/` не имеет исключения `ruff S603` для `subprocess.run`.
