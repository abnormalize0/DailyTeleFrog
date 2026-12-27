# Design: 0173. Разделить получение ленты статей на три отдельных метода для конкретных лент

## 1. Архитектура по слоям

- **`src/db/scheme/`** — схема БД и индексы **не изменяются** (используются существующие таблицы `articles`, `article_tags`, `article_reactions`, `user_relations`, `tag_relations` и составные индексы, включая `ix_articles_is_deleted_creation_date_id`).
- **`src/db/article_feed.py` и `src/db/article.py`:**
  - Единая параметризованная выборка ленты по виду ленты (`popular` / `new` / `personal`) с фиксированной сортировкой по убыванию (`DESC`); ветка `ascending` и типы `SortColumn` / `SortDirection` удаляются, чтобы не оставлять мёртвый код «про запас».
  - Для `popular`: сортировка `rating DESC, id DESC`, расчёт нижней границы окна `window_start = round(time.time() * 1000) - duration(period)` при отсутствии курсора (для `day`/`week`/`month`/`year`; для `all` — `None`), а при наличии курсора — использование `window_start` из курсора; условие `creation_date >= window_start` применяется **до** вычисления рейтинга в производной таблице `rated_articles`, чтобы сузить выборку по индексу `ix_articles_is_deleted_creation_date_id`.
  - Для `new`: сортировка `creation_date DESC, id DESC`, опциональные `lower_date`/`upper_date` и `lower_rating`/`upper_rating` напрямую в `WHERE` без производной таблицы рейтинга.
  - Для `personal`: то же, что `new`, плюс обязательный авторизованный `username` (`ValueError` при `username is None` для защиты от тихого фолбэка) и фильтр подписок на авторов/теги (`OR`).
  - Формат курсора (`FeedCursor`, base64url без `=`):
    - `new` / `personal`: `{"f": "new"|"personal", "v": int, "id": int}`;
    - `popular`: `{"f": "popular", "p": "day"|"week"|"month"|"year"|"all", "w": int|null, "v": int, "id": int}` (`w` — `int` в `INT64` для `day`/`week`/`month`/`year`, строго `null` для `all`).
    - При декодировании сначала проверяется синтаксис, набор ключей, типы и границы `INT32`/`INT64` (ошибка → `"invalid cursor"`), затем соответствие `f` и (для `popular`) `p` текущему запросу (ошибка → `"cursor does not match current feed parameters"`).
- **`src/backend.py`:**
  - Общая функция сборки порции ленты вызывает `article.feed_get` и пакетную загрузку превью `article.previews_by_ids` (`O(1)` SQL-запросов без `articles.body`, с пропуском статей, мягко удалённых между выборкой ID и загрузкой превью).
- **`src/api/schemas/articles.py` и `src/api/schemas/__init__.py`:**
  - Вместо `ArticlesGetQuery` вводятся общая база фильтров ленты (`limit`, `cursor`, `lower_rating`, `upper_rating`, `include_tags`, `exclude_tags`, `include_authors`, `exclude_authors`) и три специализированные query-схемы:
    - `ArticlesPopularGetQuery` (добавляет `period` из единого определения в `src/db/article_feed.py`, декодирует курсор для `feed="popular"` + `period`, без `lower_date`/`upper_date`);
    - `ArticlesNewGetQuery` (добавляет `lower_date`/`upper_date`, проверяет `lower_date <= upper_date`, декодирует курсор для `feed="new"`);
    - `ArticlesPersonalGetQuery` (аналогично `new`, декодирует курсор для `feed="personal"`).
  - Схемы ответа `ArticlesFeedResponse` и `ArticlePreviewResponse` остаются общими для всех трёх маршрутов.
- **`src/api/routes/` и `src/api/registry.py`:**
  - `src/api/routes/articles.py`: удаляются регистрация `articles_get` и обработчик `api_articles_get`; остаётся `POST /articles` (`api_articles_post`). Общий хелпер сборки JSON-ответа с прямой вставкой `article_preview` (без повторной десериализации/сериализации) переиспользуется тремя маршрутами лент.
  - Три новых файла маршрутов (по правилу 1 файл на путь из `ADR 0004` и 1:1 проверке `quality/quality_checks.py`):
    - `src/api/routes/articles_popular.py` (`GET /articles/popular`, `operation_id="articles_popular_get"`, `auth="optional"`);
    - `src/api/routes/articles_new.py` (`GET /articles/new`, `operation_id="articles_new_get"`, `auth="optional"`);
    - `src/api/routes/articles_personal.py` (`GET /articles/personal`, `operation_id="articles_personal_get"`, `auth="required"`).
  - Все три модуля подключаются в `src/api/routes/__init__.py`. Маршруты `/articles/popular`, `/articles/new`, `/articles/personal` не конфликтуют с `/articles/<int:article_id>` в маршрутизаторе Flask (строгий целочисленный конвертер `<int:...>`).

## 2. Жизненный цикл транзакции и конкурентность

- Все три эндпоинта — операции только чтения (`GET`), без записей в БД.
- Каждый обработчик открывает ровно одну сессию `with get_session() as session:` под `READ COMMITTED` (`ADR 0009`), выполняет `optional_auth` (для `popular` и `new`) или `require_auth` (для `personal`), получает ленту и завершает транзакцию `session.commit()` (при ошибке `session.rollback()`).
- В `GET /articles/personal` подписки и чёрные списки читаются согласованно по одному запросу на таблицу связей (`user_relations`, `tag_relations`) — единый MVCC-снимок под `READ COMMITTED` исключает одновременное попадание цели в оба списка при параллельном переключении.
- Строгие строковые блокировки (`FOR UPDATE`/`FOR SHARE`) для чтения лент не требуются (`ADR 0019` §1.1); таблица атомарности `ADR 0009` уже покрывает все `GET`-методы («Все `GET` | нет | тест не нужен») без необходимости правок.
- Мягкое удаление статьи между отбором ID и пакетной загрузкой превью под `READ COMMITTED` пропускается без `404`.

## 3. Обработка ошибок

| Условие | `ErrorType` | HTTP | `detail` / `pointer` |
|---|---|---|---|
| `limit` вне `1..50` или неканонический `int` | `InvalidParameters` | 422 | `/limit` |
| `period` не в `['day', 'week', 'month', 'year', 'all']` (на `/popular`) | `InvalidParameters` | 422 | `/period`: `must be one of ['day', 'week', 'month', 'year', 'all']` |
| `lower_date` / `upper_date` на `/popular`, `period` на `/new` или `/personal`, либо `sort_column`/`sort_direction`/`include_nonsub` на любой ленте | `InvalidParameters` | 422 | `/<field>`: `unknown field` |
| `lower_date > upper_date` (на `/new`, `/personal`) | `InvalidParameters` | 422 | `/lower_date`: `must be less than or equal to upper_date` |
| `lower_rating > upper_rating` | `InvalidParameters` | 422 | `/lower_rating`: `must be less than or equal to upper_rating` |
| Невалидный/повреждённый/переполненный `cursor` или несогласованный `w` с `p` | `InvalidParameters` | 422 | `/cursor`: `invalid cursor` |
| Валидный `cursor` от другой ленты или другого `period` | `InvalidParameters` | 422 | `/cursor`: `cursor does not match current feed parameters` |
| Крайние пробельные/невидимые символы в `include_tags`/`exclude_tags`, превышение `30` элементов, дублирование скалярного query-параметра | `InvalidParameters` | 422 | `/<field>` или `/<field>/<idx>` |
| Отсутствующий/невалидный/истёкший токен на `/personal` либо переданный невалидный/пустой/истёкший `Authorization` на `/popular` или `/new` | `InvalidToken` | 401 | `"Missing or invalid token"` |
| Вызов удалённого `GET /articles` | Flask 405 (`about:blank`) | 405 | `The method is not allowed for the requested URL.` |

## 4. Производительность и объём чтения

- Загрузка превью: константное число `O(1)` SQL-запросов без чтения `articles.body` (статьи + авторы, пакетные лайки/дизлайки, пакетные счётчики комментариев, теги, личные реакции при авторизации).
- Для `GET /articles/new` и `GET /articles/personal` (сортировка `creation_date DESC, id DESC`): сохраняется индексный скан по `ix_articles_is_deleted_creation_date_id` (`type=ref` на первой странице, `type=range` с `key_len=13` при дизъюнктивном курсоре) без `Using filesort` и без производной таблицы рейтинга (проверяется через `EXPLAIN` в unit-тестах).
- Для `GET /articles/popular`: фильтр `creation_date >= window_start` (для `day`/`week`/`month`/`year`) применяется до подзапроса `rated_articles`, сужая число строк, для которых вычисляется рейтинг.
- Максимальный размер списочных фильтров (`30` элементов) сохраняется, чтобы `include_tags` гарантированно укладывался в лимит MySQL в 61 таблицу на join-блок даже при одновременных подписках, ЧС и расчёте рейтинга.

## 5. Рассмотренные альтернативы

- **Выбранный подход:** разделение на три пользовательские ленты (`GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`) с полным удалением `GET /articles`, чтобы сервер точно отражал пользовательские сценарии и понятия и не смешивал разную функциональность ради технического удобства; перенос фильтров по тегам/авторам/рейтингу на все три ленты и дат `lower_date`/`upper_date` на `/new` и `/personal`; фиксированный естественный порядок чтения без переключения `asc`/`desc`; `period` (`day | week | month | year | all`, по умолчанию `week`) на `/popular` с фиксацией границы окна в курсоре.
- **Отвергнутые альтернативы:**
  - *Оставить `GET /articles` как универсальный поиск:* смешивает разные пользовательские сценарии в одном месте и создаёт неоднозначность.
  - *Совмещать `period` и `lower_date`/`upper_date` на `/popular`:* усложняет сценарий выбора времени и порождает ловушку с дефолтным окном 7 дней; для произвольных дат достаточно «Новой» и «Своей ленты».
  - *Сохранить переключение направления сортировки (`ascending`/`descending`):* в продуктовых лентах разворот в обратную сторону бессмысленен — читатель всегда идёт от лучших или самых свежих публикаций вниз.
  - *Пересчитывать `now - duration(period)` на каждой странице:* посты на границе выбранного периода пропадают, пока человек читает ленту.

## 6. Затрагиваемые существующие тесты (`ALLOW_TEST_CHANGES_PATHS`)

Удаление `GET /articles`, замена `ArticlesGetQuery` тремя схемами и переход `feed_get`/`FeedCursor` на модель трёх лент с фиксированным `DESC` затрагивают следующие существующие тестовые файлы (все они должны быть переведены на новые маршруты/схемы/сигнатуры без ослабления проверок и без `skip`/`xfail`):

- **E2e-тесты (`tests/`):**
  - `tests/routes/test_articles.py` *(удалить тесты удалённого `GET /articles` с переносом всех сценариев в новые `test_articles_popular.py`, `test_articles_new.py`, `test_articles_personal.py`; обновить проверку в `test_articles_post_rejects_non_finite_floats` на `GET /articles/new`)*
  - `tests/routes/test_articles_feed.py` *(перевести на проверку `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`, кросс-ленточных курсоров и `405` для `GET /articles`)*
  - `tests/routes/test_articles_item.py` *(заменить чтение ленты с `GET /articles` на `GET /articles/new`)*
  - `tests/routes/test_users_me.py` *(заменить чтение ленты с `GET /articles` на `GET /articles/new`)*
  - `tests/routes/test_errors.py` *(проверить `Allow` без `GET` для `PATCH /articles` и заменить `("/articles", None)` в `optional_auth` на `("/articles/popular", None)` и `("/articles/new", None)`)*
  - `tests/routes/test_logging.py` *(перевести проверку длинного query на `GET /articles/new`)*
  - `tests/routes/test_tag_edge_whitespace.py` *(перевести проверку фильтров тегов в ленте на новые маршруты)*
  - `tests/routes/test_int_bounds_and_path_validation.py` *(перевести проверку `INT64`/курсора на `GET /articles/new` и `GET /articles/popular`)*
  - `tests/routes/test_int_query_path_parsing.py` *(перевести проверку канонических `int` query-параметров на `GET /articles/new` и `GET /articles/popular`)*
  - `tests/test_helpers_contract.py` *(перевести проверки OpenAPI/схем `GET /articles` на новые маршруты и схемы)*
- **Unit-тесты (`src/`):**
  - `src/api/tests/test_openapi.py`
  - `src/api/tests/test_deduplicated_helpers.py`
  - `src/api/tests/test_native_pydantic_validation.py`
  - `src/api/tests/test_shared.py`
  - `src/api/tests/test_int_query_path_parsing.py`
  - `src/api/tests/test_tag_edge_whitespace.py`
  - `src/api/tests/test_int_bounds_and_path_validation.py`
  - `src/api/tests/test_article_read_serialization.py`
  - `src/db/tests/test_article_feed.py`
  - `src/db/tests/test_article.py`
  - `src/db/tests/test_scheme.py`
  - `src/db/tests/test_canonical_relation_types.py`
  - `src/db/tests/test_canonical_reaction_types.py`
  - `src/tests/test_reaction_counts.py`
  - `src/tests/test_backend.py`
  - `src/tests/test_query_efficiency.py`
  - `src/tests/test_consistent_reads.py`

**Новые файлы e2e-тестов (не требуют `ALLOW_TEST_CHANGES_PATHS`):**
- `tests/routes/test_articles_popular.py` (`test_articles_popular_get` + негативные/граничные сценарии)
- `tests/routes/test_articles_new.py` (`test_articles_new_get` + негативные/граничные сценарии)
- `tests/routes/test_articles_personal.py` (`test_articles_personal_get` + негативные/граничные сценарии)

## 7. Синхронизация ADR, спецификаций и влияние на клиента

- **ADR к созданию/синхронизации при закрытии задачи:**
  - создать `decisions/0035-split-article-feeds.md` (`status: accepted`, `implementation: done`, `supersedes: 0028`, `scope: [backend, frontend]`, `areas: [api, db, articles, feeds]`) — фиксирует разделение на три пользовательские ленты с позиции пользовательских сценариев и понятий (чтобы не смешивать разную функциональность ради технического удобства, бессмысленность переключения `asc`/`desc`, выбор периода с дефолтом `week` и `all`, фиксация окна при листании) и переносит действующие инварианты из `0028` + последствия для `client/`;
  - `decisions/0028-articles-feed-filters-and-cursor-pagination.md` — перевести в `status: superseded`, `superseded_by: 0035`;
  - `decisions/0014-feeds-rating-and-ignore-list.md` — добавить `> [!NOTE]` про `0035` (три маршрута, период по умолчанию `week` и период `all`), обновить `files` и отметить выполненную часть чекбокса по трём лентам и периоду (оставив незавершёнными сообщества);
  - `decisions/0004-rest-api.md` — обновить примечание и строку таблицы путей (`GET /articles` → `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal` со ссылкой на `0035`);
  - `decisions/0007-input-rules.md` — обновить упоминание `GET /articles` в таблице правил ввода и тексте на три маршрута лент;
  - `decisions/0009-api-atomicity.md` — правок не требует (строка таблицы «Все `GET` | нет | тест не нужен» уже покрывает новые маршруты).
- **Спецификации к синхронизации:** `server/specs/articles.md` (основная дельта), `server/specs/users.md` (`REQ-USR-010`, ссылка на ленты), `server/specs/README.md` (описание домена `ART`).
- **Изменения в `server/openapi.json` (`breaking`):** удаляется операция `GET /articles`, добавляются `GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`.
- **Для `client/`:** перейти с `GET /articles` на три новых маршрута; убрать `sort_column`, `sort_direction`, `include_nonsub`; на «Популярной» использовать `period` (`day`/`week`/`month`/`year`/`all`) вместо `lower_date`/`upper_date`; сбрасывать `cursor` при смене ленты или `period`; обрабатывать `401` на `GET /articles/personal`.
