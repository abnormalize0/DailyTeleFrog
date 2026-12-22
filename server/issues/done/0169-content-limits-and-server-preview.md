---
id: 0169
title: Обновить лимиты контента (степени двойки), блочный body и серверную сборку превью
areas: [api, db, articles, comments, users, tests]
date: 2026-12-22
---

# 0169. Обновить лимиты контента, блочный `body` и серверную сборку превью

## Цель

Привести лимиты текстовых полей статей, комментариев и профилей к сбалансированным значениям (степеням двойки), перевести `Article.body` на структурированный набор блоков ограниченного размера и перенести сборку превью статьи на сервер (с отдельным URL-полем картинки-превью), убрав избыточные 16 МБ / 64 КБ лимиты и рассинхрон превью со статьёй.

## Контекст

- Текущие лимиты несбалансированы: `Article.body` допускает `16 МБ` произвольного JSON (`~8 млн` символов кириллицы), `ArticlePreview.preview_content` — `64 КБ` (`~32 тыс.` символов), `Article.title` — `512` символов, `User.avatar` — `4096` символов, при этом `Comment.text` ограничен `512` символами, а `User.description` — `256` символами.
- Сейчас клиент передаёт произвольный JSON в `preview` отдельно от `body`, что допускает расхождение превью с содержимым статьи и усложнит редактирование (`0087`) и черновики (`0005`).
- Все нетекстовые элементы статьи (картинки, видео и т.п.) представляются текстовыми ссылками на внешнее хранилище, поэтому базовые блоки в `body` укладываются в единый текстовый лимит `2048` символов.

## Согласованные целевые лимиты

| Сущность / поле | Было | Целевое значение | Ориентировочный макс. объём (кириллица / эмодзи) |
|---|---|---|---|
| `Article.title` | 512 симв. | **256 симв.** | 512 Б / 1 КБ |
| `Article.body` | 16 МБ (произвольный JSON) | **до 64 блоков × до 2048 симв.** (до 131 072 симв.) | ~260–280 КБ / ~530 КБ (с JSON) |
| `Article.tags` | до 30 тегов × 64 симв. | **до 30 тегов × 64 симв.** (без изменений, как в фильтрах `GET /articles`) | 4 КБ / 8 КБ |
| Картинка-превью статьи (URL) | внутри произвольного `preview` | **доп. поле URL до 2048 симв.** | 2 КБ (ASCII URL) / 8 КБ |
| Превью статьи (`article_preview`) | произвольный JSON до 64 КБ от клиента | **собирается на сервере**: `title` + 1-й блок текста (до 2048 симв.) + URL картинки-превью (до 2048 симв.) + все теги | ~6 КБ / ~16 КБ (лента 50 шт.: ~400–500 КБ / ~1.5 МБ) |
| `Comment.text` | 512 симв. | **2048 симв.** | 4 КБ / 8 КБ |
| `User.description` | 256 симв. | **1024 симв.** | 2 КБ / 4 КБ |
| `User.avatar` | 4096 симв. | **2048 симв.** | 2 КБ (ASCII URL) / 8 КБ |

## Инварианты

- Все ограничения длины в `VARCHAR(N)` и Pydantic-схемах (`src/api/schemas/`) совпадают с колонками MySQL (`_col_length`) и отражены в `server/openapi.json` (`make openapi`).
- Валидация блоков `body`, URL картинки-превью, `title`, `tags`, `Comment.text`, `User.description` и `User.avatar` остаётся нативной в Pydantic v2 (ADR `0007`, `0011`, `0025`, `0031`), с сохранением запрета NUL, суррогатов, управляющих символов (для однострочных полей) и пустых значений.
- Лента `GET /articles` по-прежнему не читает колонку `articles.body` (`MEDIUMTEXT`): собранное сервером превью хранится в `article_preview` и читается пакетом за O(1) SQL-запросов, без повторной пересериализации на чтении (`0149`) и записи (`0025`).
- Создание статьи с превью и тегами остаётся атомарным (ADR `0009`).

## Область изменений

- Схема БД: `src/db/scheme/article.py`, `src/db/scheme/article_preview.py`, `src/db/scheme/comment.py`, `src/db/scheme/user.py`.
- Логика БД и бэкенда: `src/db/article.py`, `src/backend.py`.
- Схемы и маршруты API: `src/api/schemas/base.py`, `src/api/schemas/articles.py`, `src/api/schemas/users.py`, `src/api/routes/articles.py`, `src/api/routes/articles_item.py`, `src/api/shared.py` (пересмотр `MAX_CONTENT_LENGTH`), `server/openapi.json`.
- Документация и ADR: `decisions/0007-input-rules.md` (и при изменении `MAX_CONTENT_LENGTH` — `decisions/0030-redact-error-response-logs.md`).
- Тесты: unit-тесты схем/сериализации/БД и e2e-тесты статей, комментариев и пользователей.

## Ограничения

- Изменение контракта `POST /articles` (формат `body`, замена клиентского `preview` на URL картинки-превью) и сужение лимитов `title` / `avatar` является `breaking` для клиента — перечислить все изменения для клиентской части в ADR и итоге.
- Лимит количества тегов в статье и в фильтрах `GET /articles` сохраняется на уровне `30` (связано с ограничением MySQL 8 в 61 таблицу на join-блок).
- Сохранить однократную сериализацию при записи (`0025`) и чтение без повторной пересериализации (`0149`).

## Контракт API

На **grill** перед реализацией согласовать:
1. Точную структуру элемента массива/объекта `body` (например, список блоков `[{"type": ..., "content": ...}]` или иной формат, перечень допустимых типов блоков, правила для пустого/нетекстового блока).
2. Имя, обязательность и формат нового поля URL картинки-превью в `POST /articles` (например, `preview_image` / `cover_url`, допустима ли пустая строка `""` или пропуск поля, проверка `AVATAR_PATTERN` / без control chars).
3. Правило серверной сборки превью: что берётся, если первый блок в `body` не текстовый (первый текстовый блок vs первый блок как есть), как хранится и отдаётся структура превью в `GET /articles` и `GET /articles/{id}` (сохраняется ли ключ `preview` / `preview_content` или меняется форма ответа).
4. Новые значения `MAX_CONTENT_LENGTH` (рекомендуется снизить с `20 МБ` до `2 МБ`) и `ARTICLE_BODY_MAX_BYTES` / `TEXT_MAX_BYTES`.
5. Согласование правки существующих тестов (через `ALLOW_TEST_CHANGES_PATHS`), которые сейчас проверяют прежние лимиты (`512`/`256`/`4096`/`16 МБ`) и старый формат `POST /articles`.

## Критерии приёмки

- [x] AC-01. Согласованный на grill контракт блоков `body`, серверного превью и обновлённых лимитов закреплён в `decisions/` и синхронизирован с `src/api/schemas/`, `src/db/scheme/` и `server/openapi.json` (`make openapi` без diff).
- [x] AC-02. `POST /articles` принимает структурированный `body` (до 64 блоков × до 2048 символов), `title` до 256 символов, до 30 тегов × 64 символа и URL картинки-превью до 2048 символов; превью собирается на сервере, сохраняется в `article_preview` и консистентно отдаётся в `GET /articles` и `GET /articles/{id}` без чтения `articles.body` в ленте и без повторной пересериализации.
- [x] AC-03. `Comment.text` принимает до 2048 символов, `User.description` — до 1024 символов, `User.avatar` — до 2048 символов; превышение каждого лимита (включая > 64 блоков, > 2048 символов в блоке/комментарии/URL, > 256 в `title`, > 1024 в `description`) отклоняется с `422 /errors/validation` и корректным RFC 6901 `pointer`.
- [x] AC-04. Сохранены атомарность `POST /articles`, O(1) число SQL-запросов в `GET /articles` без загрузки `articles.body`, и обновлены/добавлены unit- и e2e-тесты (включая негативные и граничные кейсы на точные границы `N` и `N + 1`).

## Проверочные сценарии

- AC-01. `test_openapi.py` и `make openapi` подтверждают синхронность схем БД, Pydantic-моделей и `server/openapi.json`.
- AC-02. Создание статьи с 64 блоками по 2048 символов (кириллица/эмодзи) и URL картинки-превью 2048 символов → `201`; чтение через `GET /articles/{id}` и `GET /articles` возвращает собранное сервером превью (`title`, первый блок, картинка, теги), при этом `GET /articles` не запрашивает `articles.body` и не вызывает `json.loads`/`json.dumps` для сырого контента.
- AC-03. Граничные негативные тесты (`422` с точным `pointer` и `detail`): 65 блоков, блок 2049 символов, `title` 257 символов, URL картинки-превью 2049 символов, 31 тег, комментарий 2049 символов, `description` 1025 символов, `avatar` 2049 символов; позитивные тесты ровно на границах `256`/`2048`/`64`/`1024`.
- AC-04. Тест атомарности `POST /articles` и e2e-тесты статей, комментариев и профилей зелёные.

## Перед закрытием

Выполнить `make openapi`, `make verify` и полный `make test`. В итоге явно перечислить breaking-изменения для клиента.

## Итог

- **Ветка** — `issue-0169-content-limits-and-server-preview`.
- **Что сделано:**
  - Обновлена схема БД (`src/db/scheme/`): `articles.title` → `String(256)`, добавлена колонка `articles.article_preview` (`Text`), удалена 1-к-1 таблица `article_preview` (`src/db/scheme/article_preview.py`), `comments.text` → `String(2048)`, `users.description` → `String(1024)`, `users.avatar` → `String(2048)`.
  - Обновлены `src/db/article.py` и `src/backend.py`: запись предсобранного `article_preview` в `articles`, удалена неиспользуемая `article.preview`, `previews_by_ids` читает `articles.article_preview` без `JOIN` и без `articles.body`, `get_article` читает `article_preview` из уже загруженной строки статьи.
  - Обновлены Pydantic-схемы (`src/api/schemas/base.py`, `src/api/schemas/articles.py`), `src/api/validation.py` (`too_short`), `src/api/text_rules.py` (`validate_raw_json_array_bytes`), `src/api/shared.py` (`MAX_CONTENT_LENGTH = 2 * 1024 * 1024`), маршруты `src/api/routes/articles.py` и `src/api/routes/articles_item.py`, а также `server/openapi.json` (`make openapi`):
    - `body`: `list[ArticleBlock]` (1..64 блока × 2048 симв., типы `text`, `heading`, `rating`, `video`, `image`; для `heading` — без управляющих символов, для `video`/`image` — `URL_PATTERN`, с `fullmatch` для отклонения завершающего `\n`);
    - `preview_text` (до 2048 симв., `allow_empty=True`, невидимые строки → `422`) и `preview_image` (до 2048 симв., `OPTIONAL_URL_PATTERN`); обязателен хотя бы один непустой;
    - `User.avatar` переведён на `OPTIONAL_URL_PATTERN` (до 2048 симв.);
    - единый ключ `article_preview` (`{"text", "image"}`) в ответах `GET /articles` и `GET /articles/{id}`;
    - удалены неиспользуемые `ARTICLE_BODY_MAX_BYTES`, `TEXT_MAX_BYTES`, `make_json_object_validator`, `JsonObject`.
  - Зафиксирован ADR `decisions/0032-content-limits-blocks-and-server-preview.md` и обновлены ссылки в `decisions/0007`, `0011`, `0030`.
  - Добавлен `src/api/tests/test_content_limits_and_preview.py` и обновлены `tests/conftest.py`, `tests/helpers.py` и затронутые unit-/e2e-тесты.
- **Причины и решения:**
  - Перенос `article_preview` в колонку `articles` (согласовано на grill) устранил лишнюю 1-к-1 таблицу и по 1 SQL-операции на запись, чтение статьи и ленту при сохранении изоляции `GET /articles` от `articles.body` и zero-reserialization вставки JSON.
  - Явные `preview_text` и `preview_image` без скрытого чтения `body` (Подвариант B) упрощают контракт студии автора и будущее редактирование (`0087`).
  - Замечание независимого ревьюера (`MAJOR`: Python `re.Pattern.match` пропускал завершающий `\n` перед `$`) исправлено заменой `.match(...)` на `.fullmatch(...)` с регрессионным тестом; `MINOR` по упоминаниям `20 МиБ` и усилению `test_articles_get` исправлены.
- **Breaking-изменения для клиента:**
  - `POST /articles`: `title` ≤ 256 (было 512); `body` — массив 1..64 объектов `{"type": "text"|"heading"|"rating"|"video"|"image", "content": "..."}` (до 2048 симв.) вместо произвольного `dict`; поле `preview` удалено, заменено на опциональные `preview_text` (≤ 2048) и `preview_image` (HTTP(S) URL ≤ 2048 или `""`), из которых хотя бы одно непусто.
  - `GET /articles` и `GET /articles/{id}`: ключи `preview_content` и `preview` переименованы в `article_preview` (`{"text": str, "image": str}`); `article.body` стал массивом блоков.
  - `POST /users` и `PATCH /users/me`: `avatar` ≤ 2048 (было 4096) и обязан быть `http(s)://` URL или `""`; `description` расширен до 1024 (было 256).
  - `POST /articles/{id}/comments`: `text` расширен до 2048 (было 512).
  - Глобальный `MAX_CONTENT_LENGTH` снижен с `20 МиБ` до `2 МиБ`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `decisions/0032-content-limits-blocks-and-server-preview.md`, `make openapi` (0 diff), `src/api/tests/test_openapi.py` и `test_schema_and_response_contracts_use_article_preview_and_2mib_limit` — PASS в `make verify` (77 passed) и `make test` | PASS |
| AC-02 | `test_articles_post`, `test_articles_get`, `test_articles_item_get`, `test_post_article_serializes_body_and_preview_once`, `test_get_article_avoids_json_loads_and_dumps_for_body_and_preview`, `test_get_articles_feed_avoids_reserialization_and_meets_50_item_budget` — PASS (`loads=0, dumps=0`, точные значения `article_preview`, без чтения `articles.body`) | PASS |
| AC-03 | `test_content_limits_and_preview.py` (14 тестов, включая `N`/`N+1`, URL и завершающий `\n`), `test_articles_post`, `test_articles_comments_post`, `test_users_post`, `test_users_me_patch` — PASS | PASS |
| AC-04 | `tests/routes/test_atomicity.py` (`test_articles_post_*`), `src/tests/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body`, `make verify` (GUARD + QUALITY GATE PASSED), `make test` (777 unit + 155 e2e = 932 passed) | PASS |

**Проверенные аналогичные места:**
- Все `re.Pattern.match` в `src/api/` — единственными были `articles.py:89, 101`, заменены на `.fullmatch(...)`; поля на Pydantic `Field(pattern=...)` (`title`, `preview_image`, `avatar`, `TagItem`) используют Rust `regex` и уже отклоняют завершающий `\n`.
- Защита `GET /articles/{id}/data` (`requested_data` отклоняет `body`, `preview`, `article_preview` с 422), `article.delete` (не читает `body`), `validate_raw_json_array_bytes` / `validate_raw_json_object_bytes` (отклоняют битый JSON, не-массивы, массивы не-объектов и `NaN`/`Infinity`).

**Оставшиеся ограничения:**
- В защищённом файле `.agents/skills/dailytelefrog-new-api-method/SKILL.md:68` осталось упоминание `TEXT_MAX_BYTES / ARTICLE_BODY_MAX_BYTES` (не правится без отдельного согласования на `ALLOW_PROTECTED_PATHS`).
