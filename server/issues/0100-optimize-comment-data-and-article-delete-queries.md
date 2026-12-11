---
id: 0100
title: Убрать лишние SQL-запросы и полные вычитки в db/comment.py и db/article.py
areas: [db, articles, comments, tests]
date: 2026-12-11
---

# 0100. Убрать лишние SQL-запросы и полные вычитки в `db/comment.py` и `db/article.py`

## Задача
Устранить избыточные обращения к БД и полные вычитки тяжёлых ORM-строк в `src/db/comment.py`, `src/backend.py` и `src/db/article.py`, а также выровнять `session.flush()` в `_remove_reaction`.

## Что известно
- В `src/db/comment.py` функции `is_liked` (строка 835) и `is_disliked` (строка 866) не принимают флаг `check_exists: bool = True` (в отличие от `src/db/article.py:182-254`). Из-за этого `src/backend.py::get_comment_data` (строки 445–467) делает `is_deleted` → `is_comment_not_exist` → повторный `is_comment_not_exist` в `is_liked` → третий в `is_disliked` → ещё один `JOIN` в `creation_date` (до 5 запросов к `comments`/`articles` на один `GET /comments/{id}/data`).
- В `src/db/article.py::delete` (строки 124–126) загружается весь ORM-объект `scheme.Article` (включая `MEDIUMTEXT body` до 16 МБ) ради проверки `author_username`/`is_deleted` и обновления `is_deleted = True`.
- В `src/db/comment.py::add` (строки 98–106) проверка `parent_exists` загружает всю строку `scheme.Comment` вместо `scheme.Comment.id`.
- В `src/db/article.py::_remove_reaction` (строки 618–623) и `src/db/comment.py::_remove_reaction` (строки 249–254) отсутствует `session.flush()` после `.delete()` (в отличие от `_set_reaction`, `auth.revoke_*` и `_remove_*_relation`).

## Готово, когда
- В `comment.is_liked` и `comment.is_disliked` добавлен `check_exists: bool = True`, а `backend.get_comment_data` проверяет существование/статус комментария (и читает `creation_date`, если запрошена) за один `SELECT` без повторных проверок.
- `article.delete` читает только `(author_username, is_deleted)` и обновляет `is_deleted` через `UPDATE` без загрузки `articles.body`; `comment.add` проверяет родителя по `scheme.Comment.id`.
- В `_remove_reaction` (`article.py` и `comment.py`) добавлен `session.flush()`.
- В `src/tests/test_query_efficiency.py` добавлены проверки на отсутствие `articles.body` в `article.delete` и на одиночную проверку существования в `backend.get_comment_data` (включая негативный кейс удалённого/несуществующего комментария).
- `make verify` и полный `make test` проходят.
