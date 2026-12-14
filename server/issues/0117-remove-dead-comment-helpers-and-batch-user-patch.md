---
id: 0117
title: Удалить мёртвые хелперы db/comment, объединить PATCH /users/me в 1 UPDATE и почистить недостижимые ветки backend.py
areas: [db, comments, users, tests]
date: 2026-12-14
---

# 0117. Удалить мёртвые хелперы `db/comment`, объединить `PATCH /users/me` в 1 `UPDATE` и почистить недостижимые ветки `backend.py`

## Задача
Удалить оставшийся после `0100` продакшн-мёртвый код в `src/db/comment.py`, сократить число SQL-запросов в многополевом `PATCH /users/me` (`backend.update_user_info`) с 3× `SELECT`/`UPDATE` до 1× `SELECT` + 1× `UPDATE` и устранить недостижимые ветки ошибок и вводящие в заблуждение докстринги в `src/backend.py`.

## Что известно
- **Продакшн-мёртвый код в `src/db/comment.py` (скрыт от `vulture` юнит-тестами):**
  - `comment.is_deleted(session, comment_id)` (`src/db/comment.py:51-72`) — 0 вызовов в продакшн-коде; вызывается только в `src/db/tests/test_comment.py:185, 199, 513, 518`.
  - `comment.creation_date(session, comment_id)` (`src/db/comment.py:820-846`) — 0 вызовов в продакшн-коде; вызывается только в `src/db/tests/test_comment.py:265, 600, 601` и `src/tests/test_query_efficiency.py:464, 490`.
  - Обе функции заменены единым `comment.get_status_and_creation_date` (`src/backend.py:447`) в задаче `0100`.
- **Избыточные `SELECT`/`UPDATE` в многополевом `PATCH /users/me`:**
  - `src/backend.py:163-186` (`update_user_info`) в цикле вызывает `user.update_avatar`, `user.update_nickname`, `user.update_description` (`src/db/user.py:454-529`). Каждая функция делает отдельный `_get_active_user` (`SELECT users.*`) и отдельный `session.flush()` (`UPDATE users`) — до 3 `SELECT` и 3 `UPDATE` одной строки PK за один запрос. Единая функция обновления полей профиля в `src/db/user.py` (вызываемая из `backend.update_user_info` или напрямую из `users_me.py`) делает 1 `SELECT`, при смене `nickname` вставляет запись в `user_name_history` и выполняет 1 `UPDATE`.
- **Недостижимые ветки и рассинхрон докстрингов в `src/backend.py`:**
  - `user.authenticate` (`src/db/user.py:259-346`) и `user.check_password` (`src/db/user.py:349-387`) безусловно возвращают `Status.ok()` (для отсутствующего/удалённого пользователя — `None`/`False`).
  - Из-за этого в `src/backend.py` ветки `if status.is_error:` после `check_password`/`authenticate` (`:223-224`, `:258-259`, `:361-362`, `:387-388`) недостижимы, а докстринги `delete_user` (`:220`) и `change_password` (`:384`) ошибочно обещают `NotFound` вместо `Forbidden ("Incorrect password")` (как корректно указано в `change_email`, `:357`).
- Правка существующих unit-тестов (`src/db/tests/test_comment.py`, `src/tests/test_query_efficiency.py`, `src/db/tests/test_user.py`) потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- Удалены неиспользуемые `comment.is_deleted` и `comment.creation_date` из `src/db/comment.py`; проверяемые в `src/db/tests/test_comment.py` и `src/tests/test_query_efficiency.py` сценарии переведены на `comment.get_status_and_creation_date` / `comment.get`.
- Многополевой `PATCH /users/me` (`nickname` + `avatar` + `description`) выполняет не более 1 `SELECT` к `users` и 1 `UPDATE users` (подтверждено тестом в `src/tests/test_query_efficiency.py`, с сохранением атомарности и истории имён).
- В `src/backend.py` убраны недостижимые ветки `if status.is_error:` после `check_password`/`authenticate` и исправлены докстринги `delete_user`/`change_password`.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
