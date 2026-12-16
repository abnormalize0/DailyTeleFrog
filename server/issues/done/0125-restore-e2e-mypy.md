---
id: 0125
title: Вернуть строгую типизацию tests в Quality Gate
areas: [quality, tests]
date: 2026-12-15
priority: P1
audit: "0120"
findings: [AUD-011]
---

# 0125. Вернуть строгую типизацию tests в Quality Gate

## Цель

Устранить диагностику в e2e и постоянно проверять каталог при `make verify`.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P1 · AUD-011.

После #52 строгий прогон проходил. В `afe4b6f` каталог исключили, #104 вернула только `quality/`. `quality/quality_checks.py:145` пропускает `tests/`. На срезе аудита прямой прогон дал 117 ошибок в 30 файлах.

## Инварианты

Любая ошибка строгой типизации в e2e влияет на результат `make verify` так же, как ошибка в других проверяемых каталогах.

## Первопричина

Успех инструмента зависит от переданных целей. После удаления `tests` из списка целей новые ошибки e2e больше не влияли на результат Gate.

## Область изменений

`collect_mypy_findings`, тесты скриптов в `quality/tests`, `pyproject.toml`, `tests/conftest.py`, `tests/helpers.py` и все `tests/routes/`. Сверить состояние после 0121 и 0122.

## Ограничения

Сохранить строгий режим, утверждения и семантику фикстур. Не применять подавления, исключения путей и необоснованный Any.

## Критерии приёмки

- [x] AC-01 (AUD-011). Прямой `mypy --strict tests` проверяет весь каталог без ошибок. Сохранены цели `src`, `start.py`, `quality`.
- [x] AC-02 (AUD-011). Проверка самого Gate фиксирует обязательный охват `tests` и передачу непустой диагностики в ошибочный результат.

## Проверочные сценарии

- AC-01. Сохранить текущую сводку до исправлений, затем сопоставить проверяемые файлы с каталогом и повторить строгий прогон. Прогнать e2e после изменения типов фикстур.
- AC-02. На изолированном тестовом примере оставить ошибку только в e2e. Проверить ненулевой результат и путь диагностики, затем убрать ошибку и подтвердить успех.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0125-restore-e2e-mypy`.
- **Что сделано** —
  - В `quality/quality_checks.py` (`collect_mypy_findings`) добавлена цель `"tests"` в основной прогон mypy (`["src", "start.py", "tests"]`), при сохранении отдельного прогона `["quality"]`.
  - В `quality/tests/test_quality_scripts.py` обновлён `test_collect_mypy_checks_quality_dir_separately` и добавлен тест `test_quality_gate_fails_on_e2e_mypy_error_and_passes_when_fixed`, запускающий реальный `mypy` через `quality_gate.main()` на изолированном проекте с ошибкой только в `tests/`.
  - В `tests/helpers.py` добавлены строгие типы фикстур (`AddUserFixture`, `AddArticleFixture`, `AddCommentFixture`, `LikeArticleFixture`, `FailWriteFixture`, `ReadAllRowsFixture`) и хелпер `_as_query_params`, устранены все 7 ошибок строгой типизации без `Any` и подавлений.
  - В `tests/conftest.py` добавлены строгие аннотации параметров и возвращаемых значений фикстур (12 ошибок) без изменения семантики.
  - В 28 файлах `tests/routes/*.py` проставлены аннотации параметров фикстур и устранены 9 ошибок узких типов (`sorted`/`in`/`int`/`Mapping`), суммарно сведено к нулю все 120 базовых ошибок в 30 файлах.
- **Причины и решения** — после исключения `tests` из целей `collect_mypy_findings` ошибки типизации в e2e перестали влиять на результат `make verify`. Возврат `"tests"` в `["src", "start.py", "tests"]` сохраняет единый контекст проверки `tests` вместе с `src` (без повторного парсинга `src`), а `quality/` остаётся отдельным вызовом из-за `mypy_path = "quality"`. Типы фикстур вынесены в `tests/helpers.py`, чтобы избежать импорта из `tests/conftest.py` и циклов.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-011) | До правок: `mypy --strict tests` → `Found 120 errors in 30 files (checked 37 source files)`. После правок: `find tests -name '*.py'` = 37 файлов, `.venv/bin/python -m mypy --strict tests` → `Success: no issues found in 37 source files`; `make verify` (`QUALITY GATE PASSED`, цели `["src", "start.py", "tests"]` и `["quality"]` сохранены); `make test` → `671` unit + `140` e2e `passed`. | PASS |
| AC-02 (AUD-011) | Red-фаза до правки `quality/quality_checks.py`: оба теста в `quality/tests/test_quality_scripts.py` упали на ожидаемых `assert`. После правки: `test_collect_mypy_checks_quality_dir_separately` и `test_quality_gate_fails_on_e2e_mypy_error_and_passes_when_fixed` прошли (`60 passed` в `make verify`). | PASS |

**Проверенные аналогичные места** —
- `quality/quality_checks.py` и `quality/quality_gate.py`: `black`, `ruff` и `collect_suppression_findings` уже охватывают `tests/`; `src/**/tests/` и `src/conftest.py` покрываются целью `src`; `collect_vulture_findings` намеренно пропускает `tests/`.
- Остальные 7 неизменённых файлов в `tests/routes/` (`test_cors.py`, `test_db_guard_e2e.py`, `test_health.py`, `test_logging.py`, `test_openapi.py`, `test_tag_edge_whitespace.py`, `test_users.py`) проверены прямым `mypy --strict tests` (37/37 файлов без ошибок).
