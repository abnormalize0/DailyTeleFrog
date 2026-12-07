---
id: 0026
title: Отдавать метаданные и реакции комментариев сразу в GET /articles/{id}
areas: [api, db, articles, comments, tests]
date: 2026-11-23
---

# 0026. Отдавать метаданные и реакции комментариев сразу в GET /articles/{id}

## Проблема
`GET /articles/{id}` отдаёт дерево комментариев только с `id`, `parent_id`, `is_deleted`, `author_username`, `text` и `answers` — без `creation_date`, `likes`, `dislikes`, `rating`, `is_liked` и `is_disliked`. Чтобы отобразить полноценную ветку комментариев, клиент вынужден делать отдельный `GET /comments/{id}` на каждый комментарий (N+1 по HTTP).

## Как возникает и к чему приводит
- *Как возникает:* `src/db/comment.py::from_article` не выбирает `creation_date`, не принимает `username` вызывающего (из `src/backend.py::get_article` он туда не передаётся) и не проверяет `Article.is_deleted.is_(False)` (при прямом вызове или гонке удаления статьи под `READ COMMITTED` может отдать комментарии удалённой статьи вместо `NotFound`). Счётчики и флаги реакций комментариев вообще не собираются при загрузке статьи.
- *Негативный эффект:*
  - открытие статьи со 100 комментариями требует 101 HTTP-запрос (1 `GET /articles/{id}` + 100 `GET /comments/{id}`);
  - каждый `GET /comments/{id}` дополнительно открывает свою транзакцию, проверяет токен и делает несколько SQL-запросов — суммарно сотни лишних обращений к БД и заметная задержка отрисовки комментариев на клиенте.

## Желаемое поведение
- В `GET /articles/{id}` каждый **неудалённый** узел дерева `comments` дополнительно содержит `creation_date`, `likes`, `dislikes`, `rating` (`likes - dislikes`), `is_liked` и `is_disliked` (для неавторизованного запроса `is_liked` и `is_disliked` равны `False`).
- Удалённый комментарий (`is_deleted == True`) по-прежнему отдаётся только заглушкой (`id`, `parent_id`, `is_deleted: True`, `answers`), без автора, текста, даты и реакций — в соответствии с `decisions/0005-soft-delete.md`.
- Сбор счётчиков (`likes`, `dislikes`) и флагов (`is_liked`, `is_disliked`) для всех комментариев статьи выполняется пакетными SQL-запросами (O(1) запросов на статью, без N+1 в БД).
- Эндпоинт `GET /comments/{id}` сохраняется без изменений (удобен для точечного обновления счётчиков одного комментария после лайка/дизлайка).

## Готово, когда
- `GET /articles/{id}` отдаёт `creation_date`, `likes`, `dislikes`, `rating`, `is_liked`, `is_disliked` у каждого неудалённого комментария и не отдаёт их у удалённого.
- Сборка дерева комментариев с реакциями выполняется за O(1) SQL-запросов независимо от числа комментариев статьи (подтверждено unit-тестом с подсчётом запросов).
- `comment.from_article` проверяет `Article.is_deleted.is_(False)` и возвращает `NotFound` для мягко удалённой статьи.
- Обновлён `CommentTreeNodeResponse` в `src/api/schemas/articles.py`, перегенерирован `server/openapi.json` (`make openapi`), обновлены докстринг `api_articles_item_get` и тесты (`src/db/tests/test_comment.py`, `tests/routes/test_articles_item.py`); описаны новые поля для клиента.
- Полный `make test` проходит.

## Итог

- **Ветка:** `issue-0026-enrich-article-comments-tree`
- **Что сделано:**
  - В `src/db/comment.py` обновлена `answers` (добавляет `creation_date`, `likes`, `dislikes`, `rating`, `is_liked`, `is_disliked` для неудалённых комментариев и сохраняет заглушку для удалённых) и `from_article` (принимает `username` и `check_exists=True`, проверяет `Article.is_deleted.is_(False)` и возвращает `NotFound` для отсутствующей/удалённой статьи, пакетно собирает счётчики и флаги реакций за O(1) SQL-запросов через `JOIN comments`).
  - В `src/backend.py::get_article` передаются `username` и `check_exists=False` в `comment.from_article`.
  - В `src/api/schemas/articles.py` расширен `CommentTreeNodeResponse`, в `src/api/routes/articles_item.py` обновлён докстринг `api_articles_item_get`, перегенерирован `server/openapi.json`.
  - Добавлены unit-тесты в `src/db/tests/test_comment.py` (метаданные, заглушка, гость vs авторизованный, `NotFound` на удалённую/несуществующую статью, константное число SQL-запросов) и e2e-тест в `tests/routes/test_articles_item.py`.
- **Причины и решения:**
  - Пакетные запросы реакций построены через `JOIN comments ON comment_id = comments.id WHERE comments.article_id = :id AND comments.is_deleted = FALSE` вместо `IN (...)`, чтобы размер SQL оставался постоянным при большом числе комментариев и использовался индекс `ix_comments_article_id_creation_date_id`. При отсутствии активных комментариев таблицы реакций не опрашиваются.
  - В `from_article` существование статьи проверяется напрямую через `scheme.Article` (без импорта `src/db/article.py`, чтобы не создавать циклический импорт), а `backend.get_article` передаёт `check_exists=False` единообразно с остальными аксессорами (после `article.get`).
  - При работе на клиенте теперь достаточно одного `GET /articles/{id}` для отрисовки дерева комментариев с датами, счётчиками и состоянием реакций; `GET /comments/{id}` сохранён для точечного обновления.
