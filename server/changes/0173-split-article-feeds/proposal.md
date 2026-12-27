---
id: 0173
title: Разделить получение ленты статей на три отдельных метода для конкретных лент
areas: [api, articles, feeds, tests]
date: 2026-12-26
priority: P1
spec_required: true
recommended_model: pro
---

# 0173. Разделить получение ленты статей на три отдельных метода для конкретных лент

## Цель

Заменить единую универсальную ленту `GET /articles` тремя явными методами, точно отражающими пользовательские сценарии и понятия на стороне сервера (чтобы из-за технического удобства не смешивать разную функциональность в одной точке входа), в соответствии с [decisions/0014-feeds-rating-and-ignore-list.md](../../decisions/0014-feeds-rating-and-ignore-list.md):
1. **Популярная (`GET /articles/popular`)** — доступна всем (`optional_auth`), фиксированная сортировка по рейтингу (`rating DESC, id DESC`), серверный фильтр `period` (`"day"`, `"week"` по умолчанию, `"month"`, `"year"`, `"all"`), без нижнего порога рейтинга.
2. **Новая (`GET /articles/new`)** — доступна всем (`optional_auth`), фиксированная хронологическая сортировка (`creation_date DESC, id DESC`).
3. **Своя лента (`GET /articles/personal`)** — только для авторизованных пользователей (`required_auth`, `401` для гостя), фиксированная хронологическая сортировка (`creation_date DESC, id DESC`), свежие статьи по предпочтениям пользователя (сейчас формируются через подписки на авторов и теги).

Старый маршрут `GET /articles` полностью удаляется (`POST /articles` сохраняется без изменений; запрос `GET /articles` возвращает `405 Method Not Allowed`).

## Контекст и проблема

Сейчас вся выборка лент сведена в один универсальный эндпоинт `GET /articles` (`REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`), где клиенту приходится комбинировать `include_nonsub`, `sort_column`, `sort_direction`, `lower_date`/`upper_date` и `lower_rating`/`upper_rating`:
- для «Популярной» нет серверного фильтра периода (`day`/`week`/`month`/`year`/`all`) с дефолтом `7 дней` (`week`) и стабильным окном при пагинации;
- семантика доступа (`optional_auth` при `include_nonsub=true` vs `required_auth` при `include_nonsub=false`) смешана на одном URL и зависит от значения query-параметра;
- клиент должен сам собирать допустимые комбинации параметров под каждую ленту, а бессмысленное для лент переключение направления сортировки (`ascending`/`descending`) раздувает контракт.

При этом общая логика фильтрации по авторам, тегам, диапазонам рейтинга/дат, глобального чёрного списка, пакетной загрузки превью без чтения `body` и дизъюнктивной keyset/cursor-пагинации (`ADR 0028`) уже реализована и должна переиспользоваться всеми тремя методами без дублирования.

## Инварианты

- Все три ленты переиспользуют единую доменную логику фильтрации, глобального чёрного списка, пакетной сборки превью (`O(1)` SQL-запросов без чтения `articles.body`) и дизъюнктивной keyset/cursor-пагинации (`limit` 1..50, по умолчанию 20; ответ `{articles, next_cursor, has_more}`).
- Старый эндпоинт `GET /articles` удалён (`405 Method Not Allowed`, в заголовке `Allow` нет `GET`, `POST /articles` остаётся рабочим).
- Направление сортировки фиксировано (`descending`) на всех трёх лентах; параметры `sort_column`, `sort_direction` и `include_nonsub` не поддерживаются (`422 unknown field`).
- Фильтры `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`, `lower_rating`, `upper_rating` поддерживаются на всех трёх лентах; `lower_date` и `upper_date` поддерживаются только на `/articles/new` и `/articles/personal` (на `/articles/popular` дают `422 unknown field`); `period` поддерживается только на `/articles/popular` (на `/articles/new` и `/articles/personal` даёт `422 unknown field`).
- Глобальный чёрный список пользователя (авторы и теги) применяется во всех трёх лентах и не отключается параметрами запроса (включая приоритет ЧС над подписками в «Своей ленте» и над `include_authors`/`include_tags`).
- «Популярная» не имеет нижнего порога рейтинга (статьи с отрицательным рейтингом видны внизу списка, см. `ADR 0014`, `ADR 0019`), а при листании через `cursor` сохраняет зафиксированную при первом запросе нижнюю границу скользящего окна `period`, чтобы статьи на границе окна не выпадали между страницами.
- «Своя лента» (`GET /articles/personal`) доступна строго авторизованным пользователям (`401 /errors/invalid-token` для гостя); при отсутствии подписок возвращает пустую страницу (`articles: []`, `next_cursor: null`, `has_more: false`), при этом подписки и ЧС читаются согласованно в едином MVCC-снимке.
- Курсор привязан к конкретной ленте (`popular` / `new` / `personal`) и (для `popular`) к выбранному `period` и зафиксированной границе окна; передача курсора другой ленты или другого `period` отклоняется с `422 /errors/validation` по `/cursor`.
- Удалённые статьи скрыты; статьи удалённых авторов отображаются с обезличенным `author_preview: {"is_deleted": true}`, а в фильтрах `include_authors` и `exclude_authors` удалённые аккаунты трактуются как несуществующие (`ADR 0005`).
- Для запроса без заголовка `Authorization` на «Популярной» и «Новой» поля `is_liked`/`is_disliked` равны `false`; при переданном невалидном заголовке `Authorization` возвращается `401` (тихий откат к гостю запрещён, `REQ-AUTH-007`).
- Инвариант производительности при хронологической сортировке (`GET /articles/new` и `GET /articles/personal`): индексный range-скан без `filesort` и без производной таблицы рейтинга.

## Область изменений

- Целевые спецификации: `server/specs/articles.md` (`REQ-ART-003`, `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`, `REQ-ART-010`, новые `REQ-ART-011`, `REQ-ART-012`, `REQ-ART-013`), а также текстовые упоминания `GET /articles` в `server/specs/users.md` (`REQ-USR-010`) и `server/specs/README.md`.
- Маршруты, схемы и контракт: `server/src/api/routes/articles.py`, новые `articles_popular.py`, `articles_new.py`, `articles_personal.py`, `routes/__init__.py`, общий хелпер ответа ленты, `server/src/api/schemas/articles.py`, `schemas/__init__.py`, `server/src/api/registry.py`, `server/openapi.json`.
- Слой `backend` / `db`: `server/src/backend.py`, `server/src/db/article.py`, `server/src/db/article_feed.py` (переход на три ленты `popular`/`new`/`personal`, `period` со скользящим окном, фиксированная сортировка `DESC` без мёртвого кода `ascending`, новый формат курсора с привязкой к ленте, периоду и границе окна).
- Тесты: новые e2e-тесты `tests/routes/test_articles_popular.py`, `tests/routes/test_articles_new.py`, `tests/routes/test_articles_personal.py` и согласованное обновление существующих тестов, завязанных на удалённый `GET /articles` / `ArticlesGetQuery` / старую сигнатуру `feed_get` и `FeedCursor` (точный перечень в `design.md`).
- Релевантные ADR: новый `decisions/0035-split-article-feeds.md` (`supersedes: 0028`), перевод `decisions/0028-articles-feed-filters-and-cursor-pagination.md` в `superseded`, синхронизация `decisions/0014-feeds-rating-and-ignore-list.md`, `decisions/0004-rest-api.md` и `decisions/0007-input-rules.md`.

## Ограничения

- Нереализованные механизмы из `ADR 0013` / `0014` / `0015` / `0016` / `0017` (сообщества, платные подписки и приоритет `Платная подписка > Глобальный игнор-лист`, бан от автора, закладки, настройка стартовой ленты) в эту задачу **не входят**.
- Схема БД таблиц `articles`, `article_tags`, `article_reactions`, `user_relations`, `tag_relations` и существующие индексы не меняются.
- **Влияние на `client/` (`breaking`):** старый маршрут `GET /articles` удаляется; клиент должен перейти на `GET /articles/popular`, `GET /articles/new` и `GET /articles/personal`, убрать `sort_column`, `sort_direction`, `include_nonsub`, передавать `period` на `/articles/popular` (без `lower_date`/`upper_date`) и сбрасывать `cursor` при переключении ленты или `period`.
- Изменение существующих тестов требует согласования через `ALLOW_TEST_CHANGES_PATHS` (полный список зафиксирован в `design.md` и утверждается вместе со спекой на Human Gate).

## Контракт API

Три отдельных `GET`-эндпоинта с общим ответом `200 OK` `{"articles": [...], "next_cursor": str | None, "has_more": bool}` (превью без `body`):

- **`GET /articles/popular`** (`operation_id`: `articles_popular_get`, `optional_auth`):
  - сортировка фиксирована: `rating DESC, id DESC`, без нижнего порога рейтинга;
  - query-параметры: `limit` (`1..50`, по умолчанию `20`), `cursor` (до `256` символов), `period` (`"day" | "week" | "month" | "year" | "all"`, по умолчанию `"week"` — скользящие окна `24ч / 7д / 30д / 365д` и без ограничения для `"all"`), `lower_rating`, `upper_rating` (`INT64`, `>=`/`<=`), `include_tags`, `exclude_tags` (до `30`, `x-no-edge-whitespace`), `include_authors`, `exclude_authors` (до `30`);
  - `lower_date` и `upper_date` не принимаются (`422 unknown field`).
- **`GET /articles/new`** (`operation_id`: `articles_new_get`, `optional_auth`):
  - сортировка фиксирована: `creation_date DESC, id DESC`;
  - query-параметры: `limit`, `cursor`, `lower_date`, `upper_date` (`INT64`, `>=`/`<=`), `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`;
  - `period` не принимается (`422 unknown field`).
- **`GET /articles/personal`** (`operation_id`: `articles_personal_get`, `required_auth`):
  - сортировка фиксирована: `creation_date DESC, id DESC`, только статьи по подпискам пользователя на авторов или теги (`OR`);
  - query-параметры: те же, что у `GET /articles/new` (`limit`, `cursor`, `lower_date`, `upper_date`, `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`; `period` → `422 unknown field`);
  - без валидного токена возвращает `401 /errors/invalid-token` (`"Missing or invalid token"`).
- **`GET /articles`** удалён (`405 Method Not Allowed`).

Все продуктовые развилки закрыты на `grill` и отражены в `spec.md` и `design.md`.

## Критерии приёмки

- [ ] AC-01. Реализованы три отдельных `GET`-метода (`/articles/popular`, `/articles/new`, `/articles/personal`) с общим ответом `{articles, next_cursor, has_more}` и пакетной загрузкой превью без чтения `articles.body`, а старый маршрут `GET /articles` удалён (`405 Method Not Allowed`, при сохранении `POST /articles`).
- [ ] AC-02. `GET /articles/popular` (`optional_auth`) сортирует по `rating DESC, id DESC`, не скрывает статьи с отрицательным рейтингом, поддерживает `period` (`"week"` по умолчанию, `"day"`, `"month"`, `"year"`, `"all"`) с фиксацией `period` и нижней границы окна в `cursor`, поддерживает фильтры тегов/авторов и `lower_rating`/`upper_rating`, отклоняет невалидный `period` и `lower_date`/`upper_date` с `422`.
- [ ] AC-03. `GET /articles/new` (`optional_auth`) сортирует по `creation_date DESC, id DESC` (индексный range-скан без `filesort`), доступна гостям (`is_liked/disliked=false`) и залогиненным (при невалидном `Authorization` — `401`), поддерживает фильтры тегов/авторов, `lower_date`/`upper_date` и `lower_rating`/`upper_rating` (`lower > upper` → `422`), отклоняет `period` с `422`.
- [ ] AC-04. `GET /articles/personal` (`required_auth`) сортирует по `creation_date DESC, id DESC` (индексный range-скан без `filesort`), отдаёт только статьи по подпискам на авторов и теги (`OR` без дубликатов; пустой список при отсутствии подписок), поддерживает те же фильтры, что и `GET /articles/new`, отклоняет `period` с `422` и возвращает `401 /errors/invalid-token` гостю.
- [ ] AC-05. Глобальный чёрный список (авторы и теги) применяется во всех трёх лентах (включая приоритет ЧС над подписками и фильтрами включения); удалённые авторы обезличены в `author_preview` и трактуются как несуществующие в фильтрах по авторам; `cursor` привязан к ленте, а для `popular` — также к `period` и границе окна, отклоняя битый или чужой курсор с `422 /errors/validation` по `/cursor`.
- [ ] AC-06. Контракты всех трёх маршрутов зарегистрированы в `src/api/registry.py`, обновлён `server/openapi.json` (`make openapi`), добавлены отдельные e2e-тесты (`test_articles_popular.py`, `test_articles_new.py`, `test_articles_personal.py`, включая негативные/граничные) и unit-тесты, синхронизированы `server/specs/articles.md` (плюс ссылки в `specs/users.md`, `specs/README.md`) и `decisions/` (`0035`, `0028`, `0014`, `0004`, `0007`).

## Проверочные сценарии

- AC-01. `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal` возвращают `200 OK` со схемой `{articles, next_cursor, has_more}`, карточками с `article_preview` и без `body`; `GET /articles` возвращает `405 Method Not Allowed` с `Allow` без `GET`, а `POST /articles` продолжает возвращать `201`.
- AC-02. Статьи разного возраста (`< 24ч`, `3 дня`, `15 дней`, `100 дней`, `400 дней`) и разного рейтинга (включая отрицательный): по умолчанию (`period` не передан) видны статьи за последние `7 дней` (`week`) по убыванию рейтинга (минус — внизу); `period=day` сужает выдачу до `24ч`, а переключение на `month`/`year`/`all` последовательно расширяет выдачу; при пагинации `cursor` удерживает зафиксированную нижнюю границу окна даже при сдвиге времени; невалидный `period`, `lower_date`/`upper_date`, `lower_rating > upper_rating` → `422`.
- AC-03. `GET /articles/new` без токена (`is_liked/disliked=false`), с валидным токеном (личные реакции), с невалидным/пустым `Authorization` (`401`); проверка порядка `creation_date DESC, id DESC`, фильтров дат/рейтинга/тегов/авторов, `lower_date > upper_date` → `422`, `period=day` → `422`, пагинации через `cursor` без дублей и плана `EXPLAIN` (range-скан без `filesort`).
- AC-04. `GET /articles/personal` без токена (`401 /errors/invalid-token`), с токеном без подписок (`articles: [], has_more: false, next_cursor: null`), с подписками на автора и тег (`OR` без дублей), с фильтрами дат/рейтинга/тегов/авторов, `period=day` → `422`, и единым MVCC-чтением связей.
- AC-05. Чёрный список автора/тега скрывает статью во всех трёх лентах (включая `GET /articles/personal` при подписке на тег, когда автор в ЧС, и при явном `include_authors`/`include_tags`); удалённый автор скрыт в `include_authors`/`exclude_authors` и обезличен в `author_preview`; передача курсора из `new` в `personal`/`popular`, из `personal` в `new`/`popular`, из `popular?period=day` в `popular?period=week` или `all` → `422 /errors/validation` по `/cursor` (`"cursor does not match current feed parameters"`), битый/переполненный курсор → `422` (`"invalid cursor"`).
- AC-06. `make openapi` + `make verify` + `make test` (`test_openapi.py`, `test_cors.py`, `test_articles_popular.py`, `test_articles_new.py`, `test_articles_personal.py`, unit-тесты) проходят без ошибок; спеки и ADR синхронизированы.

## Перед закрытием

1. Выполнить `make openapi`, форматирование `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review`).
3. Перенести изменения поведения в `server/specs/articles.md` (плюс ссылки в `server/specs/users.md`, `server/specs/README.md`) и синхронизировать ADR (`decisions/0035-split-article-feeds.md`, `0028`, `0014`, `0004`, `0007`).
4. Удалить папку `server/changes/0173-split-article-feeds/` и строку из `server/changes/ROADMAP.md`; вывести в финальном отчёте в чате таблицу доказательств AC и проверенные аналоги и предложить короткое однострочное сообщение коммита `#173 <короткая фраза>`.
