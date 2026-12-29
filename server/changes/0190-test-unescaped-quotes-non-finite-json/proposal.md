---
id: 0190
title: Добавить unit-тесты _count_unescaped_quotes на экранированные слэши перед NaN и Infinity
areas: [api, tests]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: flash
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-003]
---

# 0190. Добавить unit-тесты `_count_unescaped_quotes` на экранированные слэши перед `NaN` и `Infinity`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-003`, `P2`, `E1`, `A12.2`).

## Цель

Закрыть пробел силы тестов для `_count_unescaped_quotes` / `_has_bare_non_finite_token` ([app/api/text_rules.py](../../app/api/text_rules.py#L141-L184)), выявленный мутационным тестированием `mutmut`, чтобы любая поломка подсчёта экранированных кавычек и обратных слэшей гарантированно ловилась unit-тестами и не пропускала голый `NaN`/`Infinity` в HTTP-ответ (`REQ-ART-003`, `REQ-ART-006`, `REQ-SYS-003`).

## Контекст и проблема

Rust-валидатор `pydantic_core`/`jiter` пропускает сырой JSON вида `{"a":"\\","b":NaN}` как валидный `{}`. Единственная защита от отдачи невалидного RFC 8259 JSON при чтении сырых полей `articles.body` и `articles.article_preview` — `_has_bare_non_finite_token` → `_count_unescaped_quotes`.

В первом реальном прогоне `mutmut` 8 логических мутантов `_count_unescaped_quotes` (`mutmut_3`, `6`, `26`, `32`, `33`, `35`, `37`, `48`) выжили в обоих прогонах (`core` и `e2e`): все 49 мутантов функции были `no tests` в `app/`, а существующие кейсы `tests/infra/perf/test_article_serialization.py` не комбинировали `\\` / `\"\"` с голым `NaN`/`Infinity`.

## Инварианты

- `validate_raw_json_object_bytes` и `validate_raw_json_array_bytes` отклоняют `ValueError` любой JSON с голым `NaN`/`Infinity` после чётного числа обратных слэшей или экранированных кавычек, и принимают валидный JSON со строковыми литералами `"NaN"`/`"Infinity"` внутри строк с экранированными слэшами и кавычками.
- Запрет моков и `skip`/`xfail` соблюдается; тесты добавляются в свободно редактируемую группу 5 (`app/api/tests/test_api_validation.py`).

## Первопричина

В `app/api/tests/test_api_validation.py` отсутствовали прямые unit-тесты на `_count_unescaped_quotes` и комбинированные сценарии экранирования в `validate_raw_json_{object,array}_bytes`.

## Область изменений

- Тесты (группа 5 `internal`, одобрение не требуется): `app/api/tests/test_api_validation.py`.
- Проверяемый код (без изменений логики): `app/api/text_rules.py:141-246`.

## Ограничения

- Не менять защищённые тесты групп 1–4 без необходимости.
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. В `app/api/tests/test_api_validation.py` добавлены параметризованные негативные тесты для `validate_raw_json_object_bytes` и `validate_raw_json_array_bytes` на кейсы `{"a":"\\","b":NaN}`, `{"a":"\"\\","b":NaN}`, `{"a":"\"\"","b":NaN}`, `{"a":"x\\","b":Infinity}`, `{"a":"NaN","b":NaN}` (и аналогичные массивы), а также позитивные кейсы со строковым `NaN`/`Infinity` после нечётного/чётного числа слэшей (`[{"type":"text","content":"x\\\\\"NaN\""}]`).
- [ ] AC-02. Прогон `make mutate TARGET="app.api.text_rules.x__count_unescaped_quotes*"` в `server-test` убивает все 8 логических мутантов (`mutmut_3`, `6`, `26`, `32`, `33`, `35`, `37`, `48`; выжившими могут оставаться только математически эквивалентные по модулю 2 и недостижимые для валидного JSON `m29`/`m30`/`m34`/`m44`/`m49`).

## Проверочные сценарии

- AC-01. Запустить `make test-unit` → новые тесты проходят.
- AC-02. Запустить `make mutate TARGET="app.api.text_rules.x__count_unescaped_quotes*"` и проверить, что ни один из 8 логических мутантов не выжил.

## Перед закрытием

1. Выполнить `black`, `make verify` и `make test-unit` / `make mutate TARGET="app.api.text_rules.x__count_unescaped_quotes*"`.
2. Проверить критерий пропуска ревью (локальная правка `<= 100` строк в 1 файле `app/api/tests/` без схемы/Auth/контракта) или пройти `dailytelefrog-self-review`.
3. Удалить `server/changes/0190-test-unescaped-quotes-non-finite-json/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и предложить сообщение коммита `#190 ...`.
