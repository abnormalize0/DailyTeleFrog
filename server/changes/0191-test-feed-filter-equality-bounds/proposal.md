---
id: 0191
title: Добавить тесты равенства границ lower_rating == upper_rating и lower_date == upper_date
areas: [api, articles, tests]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: flash
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-004]
---

# 0191. Добавить тесты равенства границ `lower_rating == upper_rating` и `lower_date == upper_date`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-004`, `P2`, `E2`, `A12.2`).

## Цель

Закрыть пробел тестов на включительные границы равенства `lower_rating == upper_rating` и `lower_date == upper_date` (`REQ-ART-005`) во всех трёх лентах (`popular`, `new`, `personal`), выявленный мутационным тестированием `mutmut`.

## Контекст и проблема

По `REQ-ART-005` ([specs/articles.md](../../specs/articles.md)) фильтры `lower_rating`/`upper_rating` и `lower_date`/`upper_date` задают включительные (`>=` / `<=`) границы, поэтому `lower == upper` — валидный запрос (`200 OK`).

В первом боевом прогоне `mutmut` выжили оба граничных мутанта (`>` → `>=`):
- `app.api.schemas.articles.xǁ_ArticlesFeedBaseQueryǁ_collect_rating_bounds_errors__mutmut_5` (`app/api/schemas/articles.py:282`);
- `app.api.schemas.articles.xǁ_ArticlesChronoFeedQueryǁ_collect_chrono_bounds_errors__mutmut_6` (`app/api/schemas/articles.py:344`).

По `grep` по всему `app/` и `tests/` ни один тест детерминированно не проверяет равенство `lower_rating == upper_rating` или `lower_date == upper_date` — при регрессии `>` → `>=` запросы вернут `422`, а весь `make verify` и `make test` останутся зелёными.

## Инварианты

- При `lower_rating == upper_rating` валидация схем всех трёх лент (`ArticlesPopularGetQuery`, `ArticlesNewGetQuery`, `ArticlesPersonalGetQuery`) и `article.feed_get` принимает запрос.
- При `lower_date == upper_date` валидация хронологических лент (`ArticlesNewGetQuery`, `ArticlesPersonalGetQuery`) и `article.feed_get` принимает запрос.
- При `lower > upper` по-прежнему возвращается `422 /errors/validation` (и `ValueError` в `app/db/article.py:777-784`).

## Первопричина

Тесты проверяли только невырожденные интервалы (`lower < upper`, например `0..1`, `1..2`) и инвертированные интервалы (`lower > upper`, например `5..1`), упустив точечную границу `lower == upper`.

## Область изменений

- Тесты (группа 5 `internal`, одобрение не требуется): `app/api/tests/test_api_validation.py`, `app/db/tests/test_article_feed.py` (аналогичная проверка `_validate_feed_args` при равенстве границ).
- Опционально (только дописыванием `+`-строк в группу 1 `spec`, без правки существующих строк): `tests/spec/contracts/test_article_feeds_contract.py`.

## Ограничения

- Не менять существующие строки защищённых тестов групп 1–4.
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. В `app/api/tests/test_api_validation.py` добавлены детерминированные проверки принятия `lower_rating == upper_rating` для всех 3 схем лент (`popular`, `new`, `personal`) и `lower_date == upper_date` для `new` и `personal` (с сохранением негативных проверок `lower > upper`).
- [ ] AC-02. Прогон `make mutate TARGET="app.api.schemas.articles.*"` в `server-test` убивает оба граничных мутанта (`_collect_rating_bounds_errors__mutmut_5` и `_collect_chrono_bounds_errors__mutmut_6`).
- [ ] AC-03. Проверена аналогичная граница в `app/db/article.py:777-784` (`_validate_feed_args`) на равенстве `lower_date == upper_date` и `lower_rating == upper_rating`.

## Проверочные сценарии

- AC-01, AC-03. Запустить `make test-unit` → новые тесты проходят.
- AC-02. Запустить `make mutate TARGET="app.api.schemas.articles.*"` → оба мутанта `>` → `>=` убиты (`killed`).

## Перед закрытием

1. Выполнить `black`, `make verify` и `make test-unit` / `make mutate TARGET="app.api.schemas.articles.*"`.
2. Проверить критерий пропуска ревью (локальная правка `<= 100` строк в 1–2 файлах `app/**/tests/` без схемы/Auth/контракта) или пройти `dailytelefrog-self-review`.
3. Удалить `server/changes/0191-test-feed-filter-equality-bounds/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и предложить сообщение коммита `#191 ...`.
