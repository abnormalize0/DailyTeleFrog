---
id: 0071
title: Проверять код 1062 в IntegrityError и поправить get_user_data при requested_data=[]
areas: [db, backend, tests]
date: 2026-12-02
---

# 0071. Проверять код `1062` в `IntegrityError` и поправить `get_user_data` при `requested_data=[]`

## Проблема
1. `src/db/rows.py` (`add_if_missing`) и `src/db/article.py` (`add_tags`) перехватывают любой `IntegrityError` без проверки MySQL-кода `1062` (`ER_DUP_ENTRY`). Нарушения `FOREIGN KEY` (`1452`) или `CHECK` (`3819`) маскируются под `Status.ok()` или ложное `422 "Article tags must be unique"`.
2. `src/backend.py` (`get_user_data`) при `requested_data=[]` не проверяет существование пользователя и возвращает `(Status.ok(), {})` для несуществующего/удалённого аккаунта.

## Что нужно сделать
1. В `add_if_missing` и `add_tags` проверять MySQL-код ошибки `1062` (`ER_DUP_ENTRY`), а прочие `IntegrityError` пробрасывать или возвращать как явную ошибку.
2. В `get_user_data` проверять существование пользователя даже при `requested_data=[]`.
3. Добавить негативные/граничные unit-тесты на оба исправления.

## Готово, когда
- `IntegrityError` с кодами, отличными от `1062`, не маскируется под успех или дубликат тега.
- `get_user_data(..., requested_data=[])` возвращает ошибку для несуществующего/удалённого пользователя.
- `make verify` и `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0071-integrity-error-mysql-code-and-silent-fallbacks`
- **Что сделано:**
  - В `src/db/rows.py` добавлены константа `MYSQL_ER_DUP_ENTRY = 1062` и функция `is_duplicate_entry_error(exc)`.
  - В `src/db/rows.py` (`add_if_missing`) и `src/db/article.py` (`add_tags`) перехват `IntegrityError` ограничен кодом MySQL `1062` (`ER_DUP_ENTRY`); прочие нарушения целостности (`FOREIGN KEY` 1452, `CHECK` 3819 и др.) пробрасываются дальше.
  - В `src/backend.py` (`get_user_data`) добавлена ранняя проверка `user.is_user_not_exist(session, username=username)` с возвратом `NotFound` (`"Cannot find user with username: <username>"`), чтобы пустой `requested_data=[]` не возвращал `(OK, {})` для несуществующего или удалённого аккаунта.
  - Добавлены негативные и граничные unit-тесты в `src/db/tests/test_rows.py`, `src/db/tests/test_article.py` и `src/tests/test_backend.py`.
- **Причины и решения:**
  - `mysqlclient` передаёт MySQL errno первым элементом `exc.orig.args`; вынесение проверки в общую функцию `is_duplicate_entry_error` в `src/db/rows.py` устраняет дублирование между `rows.py` и `article.py` и безопасно обрабатывает случаи `orig is None` или пустых `args`.
  - В `get_user_data` проверка существования пользователя сделана до сбора полей по аналогии с `get_article_data` и `get_comment_data`, возвращая единый `NotFound` с нормализованным `username.lower()`. При переносе на другой DB-драйвер (не `mysqlclient`) нужно проверить формат `exc.orig.args` в `is_duplicate_entry_error`.
