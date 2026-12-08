---
id: 0084
title: Отдавать author_preview в комментариях GET /articles/{id} и скрывать удалённых авторов
areas: [api, db, comments, articles, users, tests]
date: 2026-12-08
---

# 0084. Отдавать `author_preview` в комментариях `GET /articles/{id}` и скрывать удалённых авторов

## Задача
Заменить голое поле `author_username` в узлах дерева комментариев `GET /articles/{id}` на структурированное превью автора (`author_preview`) с никнеймом, аватаром и статусом удаления, полностью скрывая данные и `username` мягко удалённого аккаунта — в полном соответствии со старым более сильным правилом «удалённый аккаунт не отдаётся вообще». Заодно устранить лишний `COUNT(*)` для `comments_count` в `backend.get_article`.

## Что известно
- Сейчас `src/db/comment.py::from_article` и `answers` возвращают у неудалённого комментария только `author_username` (без `nickname`, `avatar` и `is_deleted` автора). При отсутствии `GET /users/{username}` фронтенд не может отрисовать ник, аватар или заглушку «Удалённый аккаунт» у комментатора.
- В `decisions/0005-soft-delete.md` возникло внутреннее противоречие: п. 3 запрещает отдавать данные удалённого аккаунта (и статьи строго скрывают `username` удалённого автора через `author_preview: {"is_deleted": true}` и фильтры в `article_feed.py`), но строка 30 оставила утечку «Комментарии сохраняют `author_username`». Пользователь явно подтвердил приоритет старого правила: удалённого автора в комментариях показывать нельзя, а для активного нужны `nickname`, `avatar` и статус удаления.
- В `src/backend.py::get_article` сначала выполняется отдельный `article.comments_count` (`SELECT COUNT(*)`), а сразу за ним `comment.from_article` выгружает все комментарии статьи — под `READ COMMITTED` значения `comments_count` и фактическое число неудалённых комментариев в `comments` в одном ответе могут разойтись.

## Готово, когда
- В `decisions/0005-soft-delete.md` устранено противоречие: для комментариев зафиксировано обезличивание удалённого автора по тем же правилам, что и для статей (без раскрытия `author_username`).
- В `src/db/comment.py::from_article` выполняется `JOIN users` в том же запросе выборки комментариев (O(1) SQL-запросов, без N+1); каждый неудалённый узел комментария содержит `author_preview` (формата `AuthorPreview | DeletedAuthorPreview`: для активного — `username`, `nickname`, `avatar`, `description`, `is_deleted: False`; для мягко удалённого — только `{"is_deleted": True}`; сам удалённый комментарий по-прежнему остаётся обезличенной заглушкой без `author_preview`).
- В `src/backend.py::get_article` `comments_count` вычисляется согласованно из загруженных комментариев без отдельного `COUNT(*)`.
- Обновлён `CommentTreeNodeResponse` в `src/api/schemas/articles.py`, перегенерирован `server/openapi.json` (`make openapi`), описаны изменения для клиента.
- Обновлены и добавлены unit- и e2e-тесты (включая комментарии от удалённого пользователя и проверку отсутствия N+1 запросов).
- `make verify` и полный `make test` проходят.
