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
