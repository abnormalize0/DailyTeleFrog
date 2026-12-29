---
id: 0188
title: Устранить конфликт source и include в coverage.py для учёта start.py
areas: [quality, tests, infra]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: flash
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-005]
---

# 0188. Устранить конфликт `source` и `include` в `coverage.py` для учёта `start.py`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-005`, `P2`, `E1`, `A13.1`).

## Цель

Устранить конфликт опций `source` и `include` в `[tool.coverage.run]` ([pyproject.toml](../../pyproject.toml#L207-L208)), чтобы `make test-cov` не выдавал `CoverageWarning: --include is ignored because --source is set` и реально включал `start.py` в `coverage.json` и проверку `Tier 3` (`files=7`).

## Контекст и проблема

В [quality/check_coverage.py](../../quality/check_coverage.py#L72-L80) для `Tier 3 (infra & entrypoints)` объявлены 7 файлов, включая `start.py`. Однако в `pyproject.toml:207-208` заданы одновременно `source = ["app"]` и `include = ["app/*", "start.py"]`. В `coverage.py 7.18.1` опция `source` имеет приоритет и молча отбрасывает `include`, поэтому `make test-cov` дважды выводит `CoverageWarning: include-ignored`, а `Tier 3` считает покрытие только по `files=6`, полностью игнорируя `start.py`.

## Инварианты

- В `coverage.json` и отчёт `check_coverage.py` попадают все 73 целевых prod-файла (`Tier 1 = 31`, `Tier 2 = 35`, `Tier 3 = 7`, включая `start.py`) и 0 файлов из `*/tests/*`, `app/conftest.py`, `tests/` и `quality/`.
- Все уровневые пороги `COVERAGE GATE PASSED` (Tier 1 ≥ 95%, Tier 2 ≥ 85%, Tier 3 ≥ 70%, Overall ≥ 90%) выполняются.
- Правка защищённого `pyproject.toml` выполняется строго после `make approve-protected` от пользователя.

## Первопричина

Одновременное указание `source` и `include` в секции `[tool.coverage.run]` (`#0182`/`#0183`).

## Область изменений

- Защищённый конфиг (нужен `approved_protected.json`): `pyproject.toml:203-210` (убрать конфликт `source`/`include`, обеспечив охват `app/*` и `start.py` без `*/tests/*` и `app/conftest.py`).
- Тесты качества: `quality/tests/test_quality_scripts.py` (дописать проверку отсутствия конфликта `source`+`include` в `[tool.coverage.run]` и наличия `start.py` в конфигурации покрытия).

## Ограничения

- Не понижать пороги в `quality/check_coverage.py`.
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. Прогон `make test-cov` завершается с `COVERAGE GATE PASSED`, без предупреждений `CoverageWarning: --include is ignored` в выводе.
- [ ] AC-02. В отчёте `make test-cov` для `Tier 3 (infra & entrypoints)` указано `files=7` (включая `start.py`), а в `Overall` — `files=73`, без тестовых файлов `*/tests/*` и `conftest.py`.
- [ ] AC-03. Новый тест в `quality/tests/test_quality_scripts.py` проверяет, что в `pyproject.toml` `[tool.coverage.run]` не совмещает `source` и `include` и покрывает `start.py`.

## Проверочные сценарии

- AC-01, AC-02. Запустить `make test-cov` и проверить отсутствие строки `include-ignored` и наличие `Tier 3 (infra & entrypoints): ... files=7`.
- AC-03. Запустить `make verify` (90+ тестов, включая новый тест в `quality/tests/test_quality_scripts.py`).

## Перед закрытием

1. Выполнить `black`, `make verify` и `make test-cov` (плюс `make test`).
2. Пройти независимое ревью (`dailytelefrog-self-review` + `make check-review`, если не подпадает под критерий пропуска).
3. Удалить `server/changes/0188-fix-coverage-include-start-py/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и предложить сообщение коммита `#188 ...`.
