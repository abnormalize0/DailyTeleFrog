---
id: 0071
title: Проверять код 1062 в IntegrityError и убрать тихие фолбэки в src/db и backend
areas: [db, backend, tests]
date: 2026-12-02
---

# 0071. Проверять код `1062` в `IntegrityError` и убрать тихие фолбэки в `src/db` и `backend`

## Проблема
При аудите выявлены перехват `IntegrityError` без фильтрации кода ошибки и несколько тихих фолбэков:
1. `src/db/rows.py:38-42` (`add_if_missing`) и `src/db/article.py:135-142` (`add_tags`) перехватывают любой `IntegrityError` без проверки MySQL-кода `1062` (`ER_DUP_ENTRY`). Из-за этого нарушение `FOREIGN KEY` (`1452`) или `CHECK` (`3819`) в `add_if_missing` молча проглатывается как `Status.ok()`, а в `add_tags` выдаёт ложное `422 "Article tags must be unique"`.
2. `src/backend.py:25-26` (`_collect_fields`) молча пропускает неизвестные ключи (`if key not in accessors: continue`).
3. `src/backend.py:470-499` (`get_user_data`) при `requested_data=[]` не проверяет существование пользователя и возвращает `(Status.ok(), {})` для несуществующего/удалённого аккаунта.
4. `src/db/article_feed.py:218-225` (`apply_sort_and_bounds`) молча подменяет невалидные `sort_column` / `sort_direction` на значения по умолчанию вместо явной ошибки (`ValueError`).
5. `src/db/article.py:161-162, 191-192` и `src/db/comment.py:509-512, 541-544` (`is_liked`/`is_disliked`) возвращают `(Status.ok(), False)` для несуществующих/удалённых сущностей; при этом `comment.is_liked`/`is_disliked` при `username is None` сначала делают лишний `SELECT ... JOIN` через `is_comment_not_exist`.

## Что нужно сделать
1. В `add_if_missing` и `add_tags` проверять MySQL-код ошибки `1062` (`ER_DUP_ENTRY`), а прочие `IntegrityError` пробрасывать или возвращать как явную ошибку.
2. Убрать тихие фолбэки в `_collect_fields`, `get_user_data`, `apply_sort_and_bounds` и `is_liked`/`is_disliked`; для `comment.is_liked`/`is_disliked` при `username is None` делать ранний возврат без лишнего `SELECT`.
3. Добавить негативные/граничные unit-тесты для каждого исправления.

## Готово, когда
- `IntegrityError` с кодами, отличными от `1062`, не маскируется под успех или дубликат тега.
- Указанные тихие фолбэки и лишние запросы устранены и покрыты unit-тестами.
- `make verify` и полный `make test` проходят без ошибок.
