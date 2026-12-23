---
id: 0155
title: Исключить unit-тесты из сканирования vulture и добавить @field_validator
areas: [quality, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-008]
---

# 0155. Исключить unit-тесты из сканирования `vulture` и добавить `@field_validator`

## Цель

Убрать ложное «оживление» мёртвого продакшн-кода ссылками из `src/**/tests/` в `vulture` и корректно учитывать декоратор `@field_validator` Pydantic v2 в `pyproject.toml`.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-008`.

`quality/quality_checks.py:194-205`, `pyproject.toml:150-159`.
1. `collect_vulture_findings` передаёт в `vulture` весь каталог `src`, включая `src/tests/`, `src/api/tests/`, `src/db/tests/` и `src/conftest.py`. Любая неиспользуемая в продакшн-коде функция, у которой остался unit-тест, считается живой (первопричина `AUD-017` из аудита `0120`).
2. В `pyproject.toml:152` `ignore_decorators` содержит `@model_validator`, но не содержит `@field_validator`. При сканировании только prod-файлов `vulture` падает на `_validate_input_invariants` и `_validate_plain_dict_unicode`, которые сейчас проходят `make verify` только благодаря прямым обращениям в `src/api/tests/test_native_pydantic_validation.py:171-172`.

## Инварианты

`make verify` (`vulture`) выявляет неиспользуемые продакшн-символы независимо от наличия ссылок на них в `src/**/tests/`, при этом валидаторы Pydantic (`@field_validator`, `@model_validator`) распознаются нативно без костылей.

## Первопричина

После переноса unit-тестов внутрь `src/` (ADR `0010`) в `collect_vulture_findings` не добавили исключение `*/tests/*` и `conftest.py`, а при переходе на Pydantic v2 (`0090`) забыли внести `@field_validator` в `ignore_decorators`.

## Область изменений

- `quality/quality_checks.py` (`collect_vulture_findings` — исключение `*/tests/*` и `conftest.py`).
- `pyproject.toml` (`[tool.vulture]` `ignore_decorators` с `"@field_validator"`).
- `quality/vulture_whitelist.py` (минимальный явный whitelist для полей response-схем / атрибутов фреймворка с комментариями, зачем каждый символ нужен).
- `quality/tests/test_quality_scripts.py` (тест на выявление мёртвой prod-функции при наличии её вызова в `src/tests/test_*.py`).

## Ограничения

- Правка `quality/*` и `pyproject.toml` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Не понижать `--min-confidence 60` и не добавлять в `vulture_whitelist.py` реально мёртвый код.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-008). `collect_vulture_findings` не сканирует `src/**/tests/` и `src/conftest.py`; prod-функция, вызываемая только из unit-теста, гарантированно фиксируется `vulture`.
- [x] AC-02 (AUD-20261221-0456784-008). В `pyproject.toml` добавлен `"@field_validator"` в `ignore_decorators`, `quality/vulture_whitelist.py` содержит только обоснованные фреймворк/схемные символы, `make verify` проходит с `0` находок.

## Проверочные сценарии

- AC-01. Unit-тест в `quality/tests/test_quality_scripts.py`: на временном дереве `src/mod.py` (неиспользуемая `def orphan()`) + `src/tests/test_mod.py` (`orphan()`) запуск `collect_vulture_findings` возвращает нарушение для `orphan`.
- AC-02. Запуск `make verify` (с `ALLOW_PROTECTED_PATHS`) и `make audit-prep` подтверждает `vulture: OK (0 находок)` без ложных срабатываний на `@field_validator`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и `make audit-prep`.

## Итог

- **Ветка** — `issue-0155-vulture-exclude-unit-tests`.
- **Что сделано** — по согласованию `ALLOW_PROTECTED_PATHS`:
  - в `quality/quality_checks.py` (`collect_vulture_findings`) передача каталогов `src`/`quality` заменена на явный список prod-файлов из `iter_source_files(include_tests=False)` (исключены `src/**/tests/`, `quality/tests/` и `**/conftest.py`), а в `iter_source_files` добавлена проверка `start.py.is_file()` для устойчивости на минимальных тестовых деревьях;
  - в `pyproject.toml` (`[tool.vulture].ignore_decorators`) добавлен `"@field_validator"` при сохранении `min_confidence = 60`;
  - в `quality/vulture_whitelist.py` добавлен минимальный типизированный whitelist (проверяемый `mypy --strict`): `WerkzeugResponse.content_type`, поля Pydantic-ответов (`ArticlePreviewPayload.image`, `likes`, `dislikes` в `src/api/schemas/articles.py` и `comments.py`) и согласованные символы публичного контракта `quality/` для `quality/tests/` (`Finding.file`, `find_guard_violations`);
  - в `quality/tests/test_quality_scripts.py` обновлён `test_collect_vulture_does_not_duplicate_whitelist` и добавлены 3 теста: `test_collect_vulture_detects_prod_orphan_called_only_from_tests`, `test_collect_vulture_ignores_field_validator_without_test_references` и `test_collect_vulture_handles_empty_tree_without_crashing`.
- **Причины и решения** — `vulture` ранее получал каталоги `src` и `quality` целиком, поэтому ссылки из unit-тестов и `conftest.py` «оживляли» мёртвый код (включая `_validate_input_invariants` и `_validate_plain_dict_unicode`, для которых в `pyproject.toml` не хватало `@field_validator`). Переиспользование `iter_source_files(include_tests=False)` (Вариант A, согласованный с пользователем) даёт единый источник правды с остальными проверками `quality/`, не зависит от сегмента `tests/` выше `SERVER_ROOT` (в отличие от `--exclude "*/tests/*"`, который `vulture` сопоставляет с абсолютным путём) и одновременно закрывает ложное «оживление» кода в `quality/` и импортируемых из `quality/tests/` модулях `src/`. Типизированный whitelist гарантирует, что при переименовании или удалении поля схемы устаревшая запись сразу поймается `mypy --strict`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `quality/tests/test_quality_scripts.py::test_collect_vulture_detects_prod_orphan_called_only_from_tests` (дерево внутри `tests/repo/server`, вызовы из `src/tests/`, `src/pkg/tests/`, `src/conftest.py` и `quality/tests/` — Red: `set() != {4 orphans}` → Green: `PASSED`), `test_collect_vulture_does_not_duplicate_whitelist` (`PASSED`), `test_collect_vulture_handles_empty_tree_without_crashing` (`PASSED`) | PASS |
| AC-02 | `quality/tests/test_quality_scripts.py::test_collect_vulture_ignores_field_validator_without_test_references` (Red → Green: `PASSED`); `ALLOW_PROTECTED_PATHS=pyproject.toml,quality/quality_checks.py,quality/vulture_whitelist.py,quality/tests/test_quality_scripts.py make verify` (`GUARD PASSED`, `86 passed`, `QUALITY GATE PASSED`); `make audit-prep` (`vulture: OK (0 находок)`, `import-linter: OK (0 нарушений)`); `make test` (`896 passed` unit + `157 passed` e2e) | PASS |

**Проверенные аналогичные места** — `quality/audit_prep.py` (`build_audit_snapshot` переиспользует `collect_vulture_findings`; `_collect_duplicate_candidates` и `_collect_grep_inventory` уже используют `iter_source_files(include_tests=False)`; `_collect_imported_roots` и `collect_suppression_findings` намеренно работают с `include_tests=True`); `quality/cycle_check.py` уже отфильтровывает `tests` и `conftest.py` через `relative_to(SERVER_ROOT)`.
**Оставшиеся ограничения** — `vulture` отслеживает имена атрибутов глобально, поэтому типизированные ссылки на `image`, `likes`, `dislikes`, `file`, `content_type` в `quality/vulture_whitelist.py` действуют на одноимённые атрибуты в других модулях (однако актуальность самих whitelisted-полей гарантированно контролирует `mypy --strict`).
