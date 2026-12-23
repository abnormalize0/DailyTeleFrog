---
id: 0157
title: Блокировать unittest.skip и многострочный from pytest import в quality/guard
areas: [quality, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-016]
---

# 0157. Блокировать `unittest.skip*` и многострочный `from pytest import` в `quality/guard`

## Цель

Закрыть подтверждённые обходы запрета пропусков тестов в `quality/guard.py` (нативные для pytest декораторы `unittest.skip*`/`expectedFailure` и многострочный `from pytest import (\n skip,\n)`) без добавления нового отдельного AST-чекера (в границах ADR `0019` §1.1.4).

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-016`.

`quality/guard.py:45-50, 122-127, 155-160`. Построчный regex `SKIP_OR_XFAIL_RE` пропускает формы, которые `pytest` исполняет как пропуск теста:
1. Декораторы `unittest`: `@unittest.skip(...)`, `@unittest.skipIf(...)`, `@unittest.skipUnless(...)`, `@unittest.expectedFailure` и `from unittest import skip / skipIf / skipUnless / expectedFailure`.
2. Стандартно отформатированный `black` многострочный импорт:
   ```python
   from pytest import (
       skip,
   )
   ```
Воспроизведено E1 во временном git-репо: файл `test_multi.py` с обеими формами вернул `find_guard_violations(...) == []`.

## Инварианты

Запрет добавления `skip`/`xfail` (`AGENTS.md` п. 5) охватывает `unittest.skip*`/`expectedFailure` и многострочный `from pytest import (...)` в новых, изменённых и включённых в `ALLOW_TEST_CHANGES_PATHS` тестах (в working tree и `--cached`), не давая ложных срабатываний на обычные тесты.

## Первопричина

В [0124](0124-guard-module-pytest-marks.md) шаблон `SKIP_OR_XFAIL_RE` был расширен только на `pytestmark` построчным regex.

## Область изменений

- `quality/guard.py` (и при необходимости существующий `ast.parse` в `quality/guard_checks.py` без создания новых отдельных инструментов).
- `quality/tests/test_quality_scripts.py`.

## Ограничения

- Правка `quality/*` требует явного согласования `ALLOW_PROTECTED_PATHS`.
- Соблюдать заморозку новых самописных AST-чекеров по ADR `0019` §1.1.4 (работа строго внутри существующего `guard.py`/`guard_checks.py`).

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-016). `guard.py` блокирует `@unittest.skip`, `@unittest.skipIf`, `@unittest.skipUnless`, `@unittest.expectedFailure`, `from unittest import skip|skipIf|skipUnless|expectedFailure` и многострочный `from pytest import (\n skip|xfail|importorskip\n)` в новых, изменённых и white-listed тестах во всех 3 тестовых каталогах (`tests/`, `src/tests/`, `src/**/tests/`) и `conftest.py` (working tree и `--cached`).
- [ ] AC-02 (AUD-20261221-0456784-016). Обычные `unittest.TestCase`, `pytest.mark.parametrize`, `pytest.mark.slow` и все прежние разрешённые формы проходят без ложных срабатываний.

## Проверочные сценарии

- AC-01. Параметризованный тест в `quality/tests/test_quality_scripts.py` проверяет каждую из форм в untracked-файле, staged-индексе и разрешённом через `ALLOW_TEST_CHANGES_PATHS` старом тесте.
- AC-02. Негативная проверка на отсутствие ложных срабатываний на `unittest.TestCase`, `from pytest import raises, fixture` (в том числе многострочном) и существующих тестах репозитория (`make verify`).

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`).

## Итог

- **Статус** — Отменена (`WontFix`) по решению пользователя (`2026-12-23`, ветка `issue-0158-wire-os-image-build-arg`).
- **Что сделано** — задача снята с `issues/ROADMAP.md` и перенесена в `issues/done/` без реализации.
