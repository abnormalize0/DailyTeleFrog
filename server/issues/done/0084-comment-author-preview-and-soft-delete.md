---
id: 0084
title: Отдавать author_preview в комментариях GET /articles/{id} и скрывать удалённых авторов
areas: [api, db, comments, articles, users, tests]
date: 2026-12-08
---

# 0084. Отдавать `author_preview` в комментариях `GET /articles/{id}` и скрывать удалённых авторов

## Задача
Заменить голое поле `author_username` в узлах дерева комментариев `GET /articles/{id}` на структурированное превью автора (`author_preview`) с никнеймом, аватаром и статусом удаления, полностью скрывая данные и `username` мягко удалённого аккаунта — в полном соответствии со старым более сильным правилом «удалённый аккаунт не отдаётся вообще». Заодно устранить лишний `COUNT(*)` для `comments_count` в `backend.get_article` (считать по загруженным комментариям) и перевести лимиты `users.description` (256 символов) и `comments.text` (512 символов) с байтовых лимитов `Text` на `String(256)` / `String(512)` и `max_length` через `_col_length`.

## Что известно
- Сейчас `src/db/comment.py::from_article` и `answers` возвращают у неудалённого комментария только `author_username` (без `nickname`, `avatar` и `is_deleted` автора). При отсутствии `GET /users/{username}` фронтенд не может отрисовать ник, аватар или заглушку «Удалённый аккаунт» у комментатора.
- В `decisions/0005-soft-delete.md` возникло внутреннее противоречие: п. 3 запрещает отдавать данные удалённого аккаунта (и статьи строго скрывают `username` удалённого автора через `author_preview: {"is_deleted": true}` и фильтры в `article_feed.py`), но строка 30 оставила утечку «Комментарии сохраняют `author_username`». Пользователь явно подтвердил приоритет старого правила: удалённого автора в комментариях показывать нельзя, а для активного нужны `nickname`, `avatar` и статус удаления.
- В `src/backend.py::get_article` сначала выполняется отдельный `article.comments_count` (`SELECT COUNT(*)`), а сразу за ним `comment.from_article` выгружает все комментарии статьи — под `READ COMMITTED` значения `comments_count` и фактическое число неудалённых комментариев в `comments` в одном ответе могут разойтись.

## Готово, когда
- В `src/db/scheme/user.py` и `src/db/scheme/comment.py` колонки `users.description` и `comments.text` переведены в `String(256)` и `String(512)`, в `src/api/schemas/base.py`, `users.py` и `articles.py` заданы лимиты `DESCRIPTION_MAX_LENGTH` (256 символов) и `COMMENT_TEXT_MAX_LENGTH` (512 символов) через `_col_length`, обновлён `decisions/0007-input-rules.md`.
- В `decisions/0005-soft-delete.md` устранено противоречие: для комментариев зафиксировано обезличивание удалённого автора по тем же правилам, что и для статей (без раскрытия `author_username`).
- В `src/db/comment.py::from_article` авторы активных комментариев загружаются пакетно через `JOIN` с `users` (O(1) SQL-запросов, без N+1 и без нарушения индексной сортировки `ix_comments_article_id_creation_date_id`); каждый неудалённый узел комментария содержит `author_preview` (формата `AuthorPreview | DeletedAuthorPreview`: для активного — `username`, `nickname`, `avatar`, `description`, `is_deleted: False`; для мягко удалённого — только `{"is_deleted": True}`; сам удалённый комментарий по-прежнему остаётся обезличенной заглушкой без `author_preview`).
- В `src/backend.py::get_article` `comments_count` вычисляется согласованно из загруженных комментариев без отдельного `COUNT(*)`.
- Обновлён `CommentTreeNodeResponse` в `src/api/schemas/articles.py`, перегенерирован `server/openapi.json` (`make openapi`), описаны изменения для клиента.
- Обновлены и добавлены unit- и e2e-тесты (включая границы 256/512 символов с 4-байтовыми эмодзи, комментарии от удалённого пользователя, проверку отсутствия N+1 запросов и отсутствия лишнего `COUNT(*)`).
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0084-comment-author-preview-and-soft-delete`
- **Что сделано:**
  - Переведены колонки `users.description` (`String(256)`) и `comments.text` (`String(512)`), добавлены `DESCRIPTION_MAX_LENGTH` и `COMMENT_TEXT_MAX_LENGTH` через `_col_length` в `src/api/schemas/base.py`, обновлены `schemas/users.py`, `schemas/articles.py` и `decisions/0007-input-rules.md`.
  - В `src/db/user.py` выделена общая функция `author_preview(...)`, на неё переведены `user.preview`, `article.previews_by_ids` и `comment.from_article`.
  - В `src/db/comment.py::from_article` и `answers` поле `author_username` заменено на `author_preview` (`AuthorPreview | DeletedAuthorPreview`, для мягко удалённого аккаунта — только `{"is_deleted": True}`); обновлены `CommentTreeNodeResponse`, докстринг `api_articles_item_get`, `openapi.py`, `openapi.json` и `decisions/0005-soft-delete.md`.
  - В `src/backend.py::get_article` `comments_count` вычисляется итеративно по уже загруженному дереву комментариев без отдельного `SELECT COUNT(*)`.
  - Обновлены 6 согласованных тестов и добавлены новые unit-тесты на `author_preview` (активный/удалённый автор, O(1) запросов при разных авторах) и отсутствие `COUNT(*)` в `get_article`.
- **Причины и решения:**
  - `String(256)` / `String(512)` + `_col_length` дают единый источник истины для БД и API; локальную dev-БД потребуется пересоздать (`create_all` не меняет существующие таблицы).
  - Авторы активных комментариев загружаются отдельным пакетным `SELECT DISTINCT ... FROM users JOIN comments` (O(1) SQL-запросов, без дублирования `avatar`/`description` по строкам комментариев): прямой `INNER JOIN` и `LEFT OUTER JOIN` в основном запросе `comments` заставляли оптимизатор MySQL 8.3 на малой таблице `users` применять `ALL` / Hash Join с `Using temporary; Using filesort`, ломая индексную сортировку по `ix_comments_article_id_creation_date_id`.
  - В `src/api/openapi.py::_strip_nullable_from_property` добавлена очистка `{"type": "null"}` из `anyOf` при >1 оставшемся варианте, чтобы `author_preview: AuthorPreview | DeletedAuthorPreview | None = None` не помечался nullable в `openapi.json`.
  - Подсчёт `comments_count` по дереву комментариев в `get_article` выполнен итеративно (стеком), чтобы безопасно работать на глубоких ветках (1100+ уровней) и исключить расхождение с деревом под `READ COMMITTED`.
