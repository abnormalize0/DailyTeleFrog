---
id: 0187
title: Исправить teardown тестовой БД в conftest и разблокировать make mutate-e2e
areas: [tests, quality, infra]
date: 2026-12-28
priority: P1
spec_required: false
recommended_model: sonnet
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-002]
---

# 0187. Исправить teardown тестовой БД в `tests/conftest.py` и разблокировать `make mutate-e2e`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-002`, `P1`, `E1`, `A12.3` / `A13.1`, а также гипотезы `E3-1`–`E3-3`).

## Цель

Обеспечить полную изоляцию тестовой БД после каждого e2e-теста (очистка таблиц и триггеров в `finally:`), разблокировать документированную команду `make mutate-e2e` на всех модулях (включая `app.api.routes.articles.*` и `app.backend.*`), и оптимизировать `make mutate-e2e` для `baseline`-аудита с актуализацией замеров времени в `docs/audit-methodology.md`.

## Контекст и проблема

В [tests/conftest.py](../../tests/conftest.py#L353-L373) фикстура `in_process_server` вызывает `_truncate_test_tables(db_engine)` только **до `yield`**, не очищая БД в `finally:`. Аналогично `server` (`tests/conftest.py:455-520`) вызывает `reset_test_schema(db_engine)` только в setup, а `fail_write` (`tests/conftest.py:702-725`) и `tests/spec/routes/test_nickname_rules.py:495` создают MySQL-триггеры без teardown `DROP TRIGGER`.

В результате:
1. Команда `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` падает (`AssertionError: assert 5 == 1`), так как DB-only тест на откатываемой `session` видит строки, оставленные предыдущим e2e-тестом.
2. Документированный запуск `make mutate-e2e TARGET="app.api.routes.articles.*"` (пример из `Makefile:146`) падает на `clean tests`, потому что `Makefile:154` передаёт каталоги в порядке `["tests/spec", "tests/infra", "tests/quality", ...]`.
3. В первом боевом аудите полный `make mutate-e2e TARGET="app.api.*"` занял ~62 мин на первые `467 / 1 683` мутанта (экстраполяция `3.5–4.0 ч` против прогноза `30–60 мин` в `docs/audit-methodology.md`), так как отдельный кэш `mutants_e2e` перебирает `756` мутантов, уже убитых в Прогоне 1 (`make mutate`, `5m 49s`).

## Инварианты

- Тесты любых двух категорий (`spec/routes`, `security/e2e`, `infra/perf`, `security/db`, `spec/contracts`) проходят в любом порядке запуска без протечки строк БД и MySQL-триггеров.
- Защита рабочей БД (`assert_safe_test_engine` в `_truncate_test_tables` и `reset_test_schema`) сохраняется безусловно.
- Изменения защищённых файлов (`tests/conftest.py`, `Makefile`) и защищённого теста (`tests/spec/routes/test_nickname_rules.py`) выполняются строго после Human Gate пользователя (`make approve-protected` / `make approve-test-change`).

## Первопричина

При введении `in_process_server` (`#0182`) и `make mutate-e2e` (`#0184`) очистка БД осталась только в setup e2e-фикстур; в штатном `pytest tests` дефект маскировался алфавитным порядком каталогов (`tests/infra/` < `tests/security/` < `tests/spec/`).

## Область изменений

- Защищённые харнессы и инфраструктура (нужен `approved_protected.json`): `tests/conftest.py` (`in_process_server`, `server`, `fail_write`), `Makefile` (`mutate-e2e` — поддержка точечного отбора неубитых мутантов Прогона 1 из `mutants/**/*.meta`, если `TARGET` не задан или через параметр).
- Защищённый тест (нужен `approved_tests.json` при правке существующих строк): `tests/spec/routes/test_nickname_rules.py:495` (гарантированный `DROP TRIGGER IF EXISTS gate_after_update_users` в `finally:`).
- Документация: `docs/audit-methodology.md` (актуализация фактических замеров `make mutate` ~6 мин и `make mutate-e2e` + регламент фильтрации уже убитых Прогоном 1 мутантов).

## Ограничения

- Не менять логику `app/` и не ослаблять существующие тесты.
- Убедиться, что добавление `_truncate_test_tables` в `finally:` не создаёт заметной регрессии времени `make test` (допустимо перенести очистку так, чтобы между двумя подряд e2e-тестами не было двойного `TRUNCATE`, при условии гарантированно пустой БД по выходу из каждого e2e-теста и при сбое внутри теста).
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. После любого теста с `in_process_server`, `server` или `fail_write` (включая случай исключения внутри теста) в тестовой БД не остаётся ни строк таблиц, ни созданных MySQL-триггеров; `tests/spec/routes/test_nickname_rules.py` удаляет `gate_after_update_users` в `finally:`.
- [ ] AC-02. Обратный порядок запуска `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` и `pytest tests/security/e2e/test_atomicity.py::test_articles_post_failed_tag_write_keeps_nothing tests/security/db/test_consistent_reads.py` проходит с кодом `0`.
- [ ] AC-03. Документированная команда `make mutate-e2e TARGET="app.api.routes.articles.x_extract_feed_filters*"` проходит `clean tests` и завершается с кодом `0`.
- [ ] AC-04. Проверены гипотезы `E3-1` (`exceeds_max_depth`) и `E3-2` (`_contains_nul`/`contains_non_finite_float` в ключах `dict`) через `make mutate-e2e` (если подтвердятся реальные пробелы тестов — зафиксировать их в отчёте или закрыть тестами), а в `docs/audit-methodology.md` обновлены реальные замеры времени `mutmut` и порядок прогона Прогона 2 без повторной проверки уже убитых Прогоном 1 мутантов.

## Проверочные сценарии

- AC-01, AC-02 (TDD Red → Green). До фикса `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` падает с `AssertionError: assert 5 == 1`; после фикса проходит `2 passed`.
- AC-03. В `server-test` выполнить `make mutate-e2e TARGET="app.api.routes.articles.x_extract_feed_filters*"` → `clean tests` и мутанты завершаются с `rc=0`.
- AC-04. Прогон `make mutate-e2e` по `app.api.text_rules.x_exceeds_max_depth*`, `x__contains_nul*`, `x_contains_non_finite_float*` + сверка времени полного `make test`.

## Перед закрытием

1. Выполнить `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review` + `make check-review`).
3. Удалить `server/changes/0187-test-db-teardown-and-mutmut-e2e-filter/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и проверенные аналоги и предложить сообщение коммита `#187 ...`.
