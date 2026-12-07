---
id: 0032
title: Унифицировать проверку существования в src/db на одиночный SELECT
areas: [db, users, articles, comments, tests]
date: 2026-11-23
---

# 0032. Унифицировать проверку существования в src/db на одиночный SELECT

## Проблема
В `src/db/` сосуществуют два конкурирующих паттерна проверки существования записи: часть функций делает один `SELECT` с `is_deleted == False` и проверяет `row is None` (`user.preview`, `article.delete`, `comment.delete`), а большинство остальных сначала вызывает `is_*_not_exist` и сразу следом делает второй почти идентичный `SELECT` той же строки.

## Как возникает и к чему приводит
- *Как возникает:* в `src/db/user.py` (`delete`, `authenticate`, `change_password`, `update_email`, `update_nickname`, `update_description`, `update_avatar`, `_get_user_field`, `_set_user_relation`), `src/db/article.py` (`get`, `like`, `dislike`) и `src/db/comment.py` (`like`, `dislike`, `creation_date`) проверка существования вынесена в отдельный `if is_*_not_exist(...): return not_found(...)`, после чего выполняется второй `SELECT` по тому же ключу (прим.: `check_password` уже переведён на одиночный `SELECT ... FOR UPDATE` через `authenticate`, но сама `authenticate` и `_set_user_relation` делают лишний `is_user_not_exist`).
- *Негативный эффект:*
  - каждая такая операция делает 2 `SELECT` вместо 1;
  - под `READ COMMITTED` между двумя `SELECT` возникает TOCTOU-окно (например, если между `is_user_not_exist` и выборкой аккаунт будет мягко удалён, второй запрос вернёт `None`);
  - в кодовой базе закреплены два разных стиля для одной и той же задачи, что путает при добавлении новых функций в `src/db/` (дополняет оптимизацию составных чтений из `issues/0022-avoid-full-row-fetches.md`).

## Желаемое поведение
- Функции в `src/db/user.py`, `src/db/article.py` и `src/db/comment.py`, которым и так нужна строка или колонка сущности, читают её за один `SELECT` с фильтром `is_deleted == False` и возвращают `not_found`, если результат `None` (по единому образцу с `user.preview`, `article.delete`, `comment.delete`).
- `is_*_not_exist` остаётся только там, где сама строка родителя не нужна, а операция идёт с другой (дочерней/связующей) таблицей (например, `backend.add_comment` проверяет наличие статьи перед вставкой комментария, `article.remove_like` проверяет наличие статьи перед `DELETE` лайка).
- В докстрингах/комментариях функций `is_*_not_exist` явно зафиксировано это правило (когда использовать `is_*_not_exist`, а когда делать одиночный `SELECT ... WHERE is_deleted == False`), чтобы при добавлении новых функций не возвращаться к двойному запросу.
- Внешнее поведение всех функций и коды ошибок (`NotFound`, `Forbidden` и т.д.) не меняются.

## Готово, когда
- Функции чтения и обновления одиночной сущности в `src/db/user.py`, `src/db/article.py` и `src/db/comment.py` не делают двойного `SELECT` одной и той же строки.
- В докстрингах/комментариях `is_*_not_exist` описана граница применения между одиночным `SELECT` и `is_*_not_exist`.
- Все существующие unit- и e2e-тесты проходят, полный `make test` зелёный.

## Итог

- **Ветка:** `issue-0032-unify-db-single-query-existence`
- **Что сделано:**
  - `src/db/user.py`: добавлены внутренние хелперы `_get_active_user` и `_existing_usernames`; функции `delete`, `authenticate` (ветка по `username`), `change_password`, `update_email`, `update_nickname`, `update_description`, `update_avatar`, `_set_user_relation`, `_remove_user_relation`, `_get_user_field` переведены на одиночный `SELECT` с `is_deleted IS FALSE`.
  - `src/db/article.py`: `like` и `dislike` переведены на одиночный `SELECT author_username ... WHERE id == article_id AND is_deleted IS FALSE` (`get` уже был на одиночном `SELECT`).
  - `src/db/comment.py`: `like`, `dislike` и `creation_date` переведены на одиночный `SELECT ... JOIN articles WHERE Comment.is_deleted IS FALSE AND Article.is_deleted IS FALSE`; в `is_liked` / `is_disliked` проверка `username is None` вынесена перед `is_comment_not_exist`.
  - В докстрингах `is_user_not_exist`, `is_article_not_exist` и `is_comment_not_exist` зафиксирована граница применения между `is_*_not_exist` (операции с дочерними/связующими таблицами) и одиночным `SELECT`.
  - В `src/tests/test_query_efficiency.py` добавлены 3 unit-теста, проверяющие число `SELECT` и граничные/негативные случаи (`NULL`-колонки `avatar`/`description`, реакции на свои сущности, мягко удалённые сущности, гость в `comment.is_liked`/`is_disliked`).
- **Причины и решения:**
  - В `_get_user_field`, `article.like`/`dislike` и `comment.like`/`dislike` используется `.first()` вместо `.scalar()`, чтобы отличать отсутствие строки (`row is None` → `NotFound`) от `NULL`-значения колонки (`avatar`, `description`, `author_username`).
  - В `user.authenticate` ветка поиска по `email` сознательно оставлена двухшаговой: первый неблокирующий `SELECT` по индексу `email`, затем блокировка строго по `PRIMARY KEY`, чтобы избежать дедлока с `update_email` (`PRIMARY` → `email`).
  - `_existing_usernames` проверяет обоих пользователей в `_set_user_relation` / `_remove_user_relation` за один `SELECT ... WHERE username IN (...) AND is_deleted IS FALSE`, сохраняя исходный порядок ошибок (`NotFound(username)` → `Forbidden(self)` → `NotFound(target)`).

