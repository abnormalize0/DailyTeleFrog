---
id: 0124
title: Проверять модульные маркеры пропуска в guard
areas: [quality, tests]
date: 2026-12-15
priority: P1
audit: "0120"
findings: [AUD-012]
---

# 0124. Проверять модульные маркеры пропуска в guard

## Цель

Распространить действующий запрет пропусков тестов на маркеры уровня модуля.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P1 · AUD-012.

`quality/guard.py:44–47,117–156` ищет формы с декоратором и прямым вызовом. Модульный `pytestmark` может исключить целую группу при неизменных тестовых функциях. Реальных отключений при аудите не обнаружено.

## Инварианты

Запрет пропуска тестов действует и для всего модуля, включая явно разрешённые правки существующих файлов.

## Первопричина

Фильтр ищет отдельные синтаксические формы. Маркер уровня модуля не требует декоратора и не меняет прежние строки тестовых функций.

## Область изменений

`SKIP_OR_XFAIL_RE`, `inspect_test_diff`, `_check_new_test_skips` в `quality/guard.py`, фикстуры временных репозиториев в `quality/tests/`. Сверить обработку индекса и новых файлов.

## Ограничения

Примеры запрещённых маркеров использовать только как данные тестов guard. Соблюдать заморозку новых AST-чекеров по ADR 0019.

## Критерии приёмки

- [x] AC-01 (AUD-012). Модульные skip, skipif и xfail отклоняются по одному и в списке во всех поддерживаемых тестовых каталогах, в том числе при белом списке.
- [x] AC-02 (AUD-012). Обычные маркеры и параметризация проходят. Действующие проверки декораторов и прямых вызовов не ослаблены.

## Проверочные сценарии

- AC-01. Во временном репозитории проверить по каждой форме новый неотслеживаемый файл, индекс и добавление строки в разрешённый старый тест. Сверить путь нарушения.
- AC-02. На тех же путях прогнать разрешённую параметризацию и старые отрицательные примеры. Убедиться, что разрешённые формы сами по себе не блокируют проверку.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0124-guard-module-pytest-marks`.
- **Что сделано** — расширен `SKIP_OR_XFAIL_RE` в `quality/guard.py` (заменено `@pytest\.mark\.(?:skip|skipif|xfail)` на `\b(?:pytest\.)?mark\.(?:skip|skipif|xfail)\b` и добавлены границы слова `\b`), добавлены тесты `test_guard_blocks_module_pytestmark_skips_in_all_test_dirs` и `test_guard_allows_regular_pytestmark_and_keeps_decorator_checks` в `quality/tests/test_quality_scripts.py`.
- **Причины и решения** — прежний шаблон требовал ведущий `@`, поэтому пропускал модульные `pytestmark = pytest.mark.skip/skipif/xfail` (по одному и в списках), не меняющие строки тестовых функций. Решение выполнено точечным расширением регулярного выражения без добавления нового AST-чекера (в соответствии с заморозкой `quality/` по ADR `0019`), с границами слова `\b` для исключения ложных срабатываний на маркеры вроде `pytest.mark.skipped` и `pytest.mark.parametrize`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `test_guard_blocks_module_pytestmark_skips_in_all_test_dirs` (`quality/tests/test_quality_scripts.py`): 6 форм (`skip`, `skipif`, `xfail` по одному, в однострочном и многострочном списках) × 3 тестовых каталога (`tests/routes`, `src/tests`, `src/db/tests`) × новый неотслеживаемый файл, staged-only индекс, правка разрешённого старого теста в working tree и индексе (`allowed_test_changes`) со сверкой пути нарушения; `make verify` (59 passed) и `make test` (unit + 140 e2e passed) | PASS |
| AC-02 | `test_guard_allows_regular_pytestmark_and_keeps_decorator_checks` (`quality/tests/test_quality_scripts.py`): `pytest.mark.slow`, `pytest.mark.usefixtures`, `pytest.mark.skipped`, `@pytest.mark.parametrize` проходят на тех же 3 путях в новом файле, индексе и белом списке (`violations == []`), а все 7 прежних запрещённых форм (`@pytest.mark.skip/skipif/xfail`, `pytest.skip/xfail/importorskip`, `from pytest import skip`) по-прежнему блокируются | PASS |

**Проверенные аналогичные места** — `quality/guard.py` (`TEST_FILE_RE`, `CONFTEST_RE`, `inspect_test_diff`, `_check_new_test_skips`, `_check_test_entry`): все поддерживаемые тестовые каталоги (`tests/`, `src/tests/`, `src/**/tests/`, `conftest.py`) и все состояния файла (`?`, `A`, `R`, `M` в working tree и `--cached` индексе) проходят через единый `SKIP_OR_XFAIL_RE`, а `skip_errs` применяются безусловно до проверки `test_allow`.
