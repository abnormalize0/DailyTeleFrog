---
id: 0019
title: Скрыть авторство удалённых аккаунтов в фильтрах ленты GET /articles
areas: [api, db, articles, users, tests]
date: 2026-11-23
---

# 0019. Скрыть авторство удалённых аккаунтов в фильтрах ленты GET /articles

## Проблема
После мягкого удаления аккаунта `author_preview` в статьях скрывает его данные (`{"is_deleted": true}`), но фильтры `include_authors` и `exclude_authors` в `GET /articles` по-прежнему сопоставляют статьи по `Article.author_username` без проверки `User.is_deleted`. Это позволяет точно узнать, какие статьи написал удалённый пользователь.

## Как возникает и к чему приводит
- *Как возникает:* в `src/db/article.py::pages_get` фильтры `include_authors` и `exclude_authors` проверяют напрямую `scheme.Article.author_username.in_(...)` и `notin_(...)`, не отсеивая удалённые аккаунты (`scheme.User.is_deleted == True`).
- *Негативный эффект:*
  - запрос `GET /articles?indexes=0&include_authors=<deleted_username>` возвращает все статьи удалённого пользователя, полностью раскрывая его авторство;
  - запрос `GET /articles?indexes=0&exclude_authors=<deleted_username>` скрывает именно его статьи — сравнив выдачу с обычной лентой, можно так же однозначно связать статьи с удалённым аккаунтом, что противоречит `decisions/0005-soft-delete.md`.

## Желаемое поведение
- В `src/db/article.py::pages_get` пользовательские фильтры `include_authors` и `exclude_authors` трактуют удалённый аккаунт так же, как несуществующий:
  - `include_authors` со значением удалённого `username` не находит его статьи (возвращает пустую выдачу, если не указаны другие активные авторы);
  - `exclude_authors` со значением удалённого `username` не исключает его статьи из ленты.
- В обычной ленте без этих фильтров статьи удалённого аккаунта по-прежнему отображаются с `author_preview: {"is_deleted": true}` (как требует `decisions/0005-soft-delete.md`).

## Готово, когда
- `GET /articles` с `include_authors=<deleted_username>` возвращает пустой список, а с `exclude_authors=<deleted_username>` не скрывает статьи удалённого автора.
- Добавлены регрессионные unit- и e2e-тесты, полный `make test` проходит.

## Итог

- **Ветка:** `issue-0019-deleted-author-feed-filter-leak`
- **Что сделано:**
  - В `src/db/article_feed.py` (`apply_exclude_filters`, `apply_include_filters`) фильтрация по `include["authors"]` и `exclude["authors"]` переведена на подзапрос по `scheme.User.username` с условием `scheme.User.is_deleted.is_(False)`, чтобы удалённые аккаунты трактовались как несуществующие.
  - В `src/api/routes/articles.py` (`api_articles_get`) уточнён контракт фильтров `include_authors` и `exclude_authors` в докстринге.
  - Добавлены регрессионные тесты `test_feed_author_filters_ignore_deleted_account` (`src/db/tests/test_article.py`) и `test_articles_get_deleted_author_filters` (`tests/routes/test_articles.py`), включая проверку регистронезависимости, смешанных списков с активными авторами и сохранения показа статей удалённого автора в обычной ленте.
- **Причины и решения:**
  - Прямое сравнение `Article.author_username.in_(...)` / `notin_(...)` позволяло однозначно связать статьи с удалённым аккаунтом в нарушение `decisions/0005-soft-delete.md`. Подзапрос по `users` с `is_deleted.is_(False)` сохраняет корректное поведение для активных и несуществующих авторов (а также личных ЧС в `apply_exclude_filters`), использует collation БД (`utf8mb4_0900_ai_ci`) и не затрагивает обычную ленту без фильтров.
  - На будущее: если появятся другие фильтры по `author_username` в ленте или поиске, их также нужно ограничивать активными пользователями (`is_deleted == False`).
