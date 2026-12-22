---
id: 0032
title: Лимиты контента (степени двойки), блочный body, проверка URL и серверная сборка article_preview
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, db, articles, comments, users, tests]
files: [server/src/db/scheme/article.py, server/src/db/scheme/comment.py, server/src/db/scheme/user.py, server/src/db/scheme/__init__.py, server/src/db/article.py, server/src/backend.py, server/src/api/schemas/base.py, server/src/api/schemas/articles.py, server/src/api/schemas/__init__.py, server/src/api/validation.py, server/src/api/text_rules.py, server/src/api/shared.py, server/src/api/routes/articles.py, server/src/api/routes/articles_item.py, server/openapi.json]
date: 2026-12-22
updated: 2026-12-22
superseded_by:
supersedes:
---

# 0032. Лимиты контента (степени двойки), блочный `body`, проверка URL и серверная сборка `article_preview`

Уточняет и обновляет лимиты ввода из [0007](0007-input-rules.md) и `MAX_CONTENT_LENGTH` из [0030](0030-redact-error-response-logs.md).

## Правило для агента
- Соблюдай единые лимиты в степенях двойки в MySQL (`src/db/scheme/`) и Pydantic-схемах (`src/api/schemas/`): `Article.title` — `256`, `Article.body` — массив `1..64` блоков `{"type", "content"}` по `2048` символов, `preview_text` — `2048`, `preview_image` — `2048`, `Comment.text` — `2048`, `User.description` — `1024`, `User.avatar` — `2048`, `tags` — `30 × 64` (без изменений).
- Для `body` допускаются ровно 5 типов блоков (`text`, `heading`, `rating`, `video`, `image`): `heading` без управляющих символов, `video` и `image` — обязательный HTTP(S) URL (`URL_PATTERN`), `text` и `rating` — многострочный непустой текст.
- Для `preview_image` и `User.avatar` применяй `OPTIONAL_URL_PATTERN` (пустая строка `""` или валидный HTTP(S) URL до 2048 символов).
- Сервер собирает `article_preview = {"text": preview_text, "image": preview_image}` (без чтения `body`), требуя хотя бы одно непустое поле из `preview_text`/`preview_image`, и хранит его JSON-колонкой `articles.article_preview` (отдельной таблицы `article_preview` нет). Во всех ответах (`GET /articles`, `GET /articles/{id}`) поле называется `article_preview`; при чтении `GET /articles` колонка `articles.body` не загружается, а сырые `body` и `article_preview` встраиваются в HTTP-ответ без повторной десериализации/сериализации.
- Глобальный `MAX_CONTENT_LENGTH` в `server/src/api/shared.py` равен `2 * 1024 * 1024` (2 МиБ).

## Контекст
Прежние лимиты были несбалансированы: `Article.body` допускал 16 МБ произвольного JSON, `preview` — 64 КБ произвольного JSON от клиента (с отдельной 1-к-1 таблицей `article_preview`), `Article.title` — 512 символов, `User.avatar` — 4096 символов, тогда как `Comment.text` был ограничен 512 символами, а `User.description` — 256. Передача произвольного `preview` усложняла редактирование статей (`0087`) и черновики (`0005`), а 1-к-1 таблица `article_preview` давала лишние `JOIN`/`SELECT`/`INSERT`.

## Решение
1. **Единые лимиты полей (степени двойки):**
   - `Article.title`: `String(256)` (`ARTICLE_TITLE_MAX_LENGTH = 256`), без управляющих символов, не пустой.
   - `Article.body`: `MEDIUMTEXT`, JSON-массив `list[ArticleBlock]` от `1` до `64` элементов (`ARTICLE_BODY_MAX_BLOCKS = 64`), `content` до `2048` символов (`ARTICLE_BLOCK_CONTENT_MAX_LENGTH = 2048`), не пустой (`x-not-blank`).
   - `Article.tags`: до `30` тегов × `64` символа (без изменений из-за лимита MySQL 8 в 61 таблицу на join-блок).
   - `preview_text`: до `2048` символов (`ARTICLE_PREVIEW_TEXT_MAX_LENGTH = 2048`), многострочный, `""` допустимо, невидимые/пробельные строки отклоняются (`x-not-blank`).
   - `preview_image`: до `2048` символов (`ARTICLE_PREVIEW_IMAGE_MAX_LENGTH = 2048`), `OPTIONAL_URL_PATTERN`.
   - `Comment.text`: `String(2048)` (`COMMENT_TEXT_MAX_LENGTH = 2048`), многострочный, не пустой.
   - `User.description`: `String(1024)` (`DESCRIPTION_MAX_LENGTH = 1024`), многострочный, `""` допустимо.
   - `User.avatar`: `String(2048)` (`AVATAR_MAX_LENGTH = 2048`), `AVATAR_PATTERN = OPTIONAL_URL_PATTERN`.
   - `MAX_CONTENT_LENGTH`: снижен с `20 МиБ` до `2 МиБ` (`2 * 1024 * 1024`); неиспользуемые байтовые ограничения `ARTICLE_BODY_MAX_BYTES`, `TEXT_MAX_BYTES` и `make_json_object_validator` удалены, так как размер `body` и `article_preview` гарантирован структурными лимитами.
2. **Структура блоков `body`:**
   - Каждый блок — строгий объект `{"type", "content"}` (`extra="forbid"`).
   - Типы `type`: `"text"`, `"heading"`, `"rating"`, `"video"`, `"image"`.
   - `"text"` и `"rating"` допускают переносы/табы; `"heading"` запрещает управляющие символы (`NO_CONTROL_CHARS_PATTERN`); `"video"` и `"image"` требуют валидный HTTP(S) URL (`URL_PATTERN`, схема `http://` или `https://`, домен с точкой или `localhost`, опциональный порт, без пробелов и управляющих символов).
3. **Серверная сборка и хранение `article_preview`:**
   - Таблица `article_preview` удалена; предсобранный JSON `{"text": preview_text, "image": preview_image}` хранится в колонке `articles.article_preview` (`Text`).
   - В `POST /articles` клиент передаёт `preview_text` и/или `preview_image`; хотя бы одно поле должно быть непустым (иначе `422 /errors/validation` с `pointer: "/preview_text"`). Блоки `body` (включая `image` и `text`) при сборке превью не читаются.
   - В ответах `GET /articles` и `GET /articles/{id}` используется единое имя поля `article_preview` со структурой `{"text": str, "image": str}`.
   - Сохраняется однократная сериализация `body` и `article_preview` при записи (`POST /articles`) и чтение без повторной десериализации/сериализации (`validate_raw_json_array_bytes` / `validate_raw_json_object_bytes`), а `GET /articles` по-прежнему не загружает `articles.body`.

## Почему
- Степени двойки (`256`, `1024`, `2048`, `64`) сбалансированы по объёму хранилища и трафика ленты (50 карточек ≤ ~400–500 КБ кириллицы / ~1.5 МБ эмодзи).
- Перенос `article_preview` в колонку `articles` убирает лишнюю 1-к-1 таблицу, `INSERT` при публикации, `SELECT` при чтении статьи и `JOIN` в ленте, сохраняя изоляцию от чтения `articles.body` в `GET /articles`.
- Единый `URL_PATTERN` для `image`, `video`, `preview_image` и `avatar` отсекает небезопасные схемы (`javascript:`, `data:`) и невалидные строки без хрупкого белого списка видеохостингов.
- Явные `preview_text` и `preview_image` без скрытого фолбэка в `body` делают контракт предсказуемым для студии автора и будущего редактирования (`0087`).

## Последствия (breaking changes для клиента)
- **`POST /articles`:**
  - `title` ограничен `256` символами (было `512`).
  - `body` — обязательный непустой массив объектов `[{"type": "text"|"heading"|"rating"|"video"|"image", "content": "..."}]` (`1..64` блока, `content` до `2048` символов) вместо произвольного JSON-объекта.
  - Поле `preview` удалено; вместо него передаются опциональные `preview_text` (до `2048` символов) и `preview_image` (HTTP(S) URL до `2048` символов или `""`), причём хотя бы одно из них должно быть непустым.
- **`GET /articles` и `GET /articles/{id}`:**
  - Ключи `preview_content` (в ленте) и `preview` (в карточке статьи) переименованы в единый ключ `article_preview` вида `{"text": str, "image": str}`.
  - В `GET /articles/{id}` поле `article.body` теперь имеет тип `list[{"type", "content"}]`.
- **`POST /users` и `PATCH /users/me`:**
  - `avatar` ограничен `2048` символами (было `4096`) и теперь обязан быть валидным `http(s)://` URL либо пустой строкой `""`.
  - `description` расширен до `1024` символов (было `256`).
- **`POST /articles/{id}/comments`:**
  - `text` расширен до `2048` символов (было `512`).
- **Общее:** `MAX_CONTENT_LENGTH` снижен с `20 МиБ` до `2 МиБ`.

## Что осталось сделать
- [x] Обновить схему БД (`articles`, `comments`, `users`, удалить таблицу `article_preview`), `src/db/article.py` и `src/backend.py`.
- [x] Обновить Pydantic-схемы, валидацию, маршруты статей, `MAX_CONTENT_LENGTH` и `server/openapi.json`.
- [x] Обновить тесты, ADR `0007`/`0011`/`0030` и прогнать `make verify` + `make test`.

## Условия пересмотра
- Появление типизированной структуры блока оценки (числовая шкала, плюсы/минусы) или дополнительных полей у блоков (например, подписи `caption` у `image`).
- Прямая загрузка медиафайлов через API (пересмотр `MAX_CONTENT_LENGTH`).
