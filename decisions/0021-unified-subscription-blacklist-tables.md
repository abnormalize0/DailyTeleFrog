---
id: 0021
title: Единые таблицы связей user_relations и tag_relations вместо раздельных таблиц подписок и блокировок
status: accepted
implementation: done
scope: [backend]
areas: [db, users, subscriptions]
files: [server/src/db/scheme/base.py, server/src/db/scheme/user_relation.py, server/src/db/scheme/tag_relation.py, server/src/db/scheme/__init__.py, server/src/db/rows.py, server/src/db/user.py, server/src/db/article_feed.py, server/src/backend.py]
date: 2026-12-01
updated: 2026-12-01
superseded_by:
supersedes:
---

# 0021. Единые таблицы связей `user_relations` и `tag_relations`

## Правило для агента
- Взаимоисключающие подписки и блокировки пользователей и тегов хранятся в единых таблицах `user_relations` и `tag_relations` с колонкой `relation_type` (`RelationType.SUBSCRIPTION` / `RelationType.BLACKLIST`) и `CHECK`-ограничением в MySQL.
- Запись и переключение состояния выполняются одним атомарным `INSERT ... ON DUPLICATE KEY UPDATE relation_type = ...` (`_set_user_relation`, `_set_tag_relation` в `src/db/user.py`) без отдельной таблицы на каждый тип связи и без `X-lock` на таблице `users`.

## Контекст
Задача `issues/0009-subscription-blacklist-race.md`. Ранее подписки и блокировки хранились в четырёх отдельных таблицах (`user_subscriptions`, `user_blacklist`, `tag_subscriptions`, `tag_blacklist`). При параллельных `PATCH /users/me` под `READ COMMITTED` транзакции не видели незакоммиченную вставку в противоположной таблице, из-за чего один и тот же пользователь или тег оказывался одновременно и в подписках, и в чёрном списке.

В `decisions/0009-api-atomicity.md` было зафиксировано условие пересмотра для раздельных таблиц: при появлении других взаимоисключающих связей стоит рассмотреть объединение в единую таблицу с полем типа.

## Решение
1. Заменить 4 таблицы на 2:
   - `user_relations` (`src/db/scheme/user_relation.py`): составной PK `(username, target_username)`, `index=True` на `target_username`, `relation_type: String(16)` с `CheckConstraint` по `RelationType`.
   - `tag_relations` (`src/db/scheme/tag_relation.py`): составной PK `(username, tag_name)` (лидирует `username`, поэтому отдельный индекс на `username` больше не нужен), `relation_type: String(16)` с `CheckConstraint` по `RelationType`.
2. Общий `RelationType(str, Enum)` объявлен в `src/db/scheme/base.py`.
3. В `src/db/user.py` (`_set_user_relation`, `_set_tag_relation`) переключение выполняется одним `INSERT ... ON DUPLICATE KEY UPDATE`. Для `user_relations` сохраняется `FOR SHARE` на `target_username` в `users` до записи связи, чтобы выровнять порядок блокировок с `user.delete` (`users` → `user_relations`) и не сохранять связь на удаляемый аккаунт.
4. Для пакетных и многополевых `PATCH /users/me` (`src/backend.py::update_user_info`) вызывается `rows.lock_user_and_targets`, который до любых изменений блокирует владельца (`FOR UPDATE`) и всех целевых пользователей (`FOR SHARE`) в каноническом порядке `ORDER BY username ASC` (по таблице `users`). Это сериализует параллельные `PATCH /users/me` одного пользователя и исключает AB-BA дедлоки как между полями профиля, тегами и списками пользователей, так и при встречных запросах `A -> B` и `B -> A`.
5. Выборка в `src/db/user.py` и `src/db/article_feed.py` фильтрует по `relation_type`.

## Почему
- **Гарантия на уровне БД:** составной PK `(username, target_username)` / `(username, tag_name)` и `CHECK` делают одновременное существование подписки и блокировки физически невозможным при любом уровне изоляции.
- **Отсутствие deadlock:** единый линейный порядок блокировки строк `users` (`ORDER BY username ASC`) в `rows.lock_user_and_targets` исключает циклы блокировок при встречных (`A -> B` и `B -> A`) и пакетных (`PATCH /users/me` с несколькими полями и списками в разном порядке) запросах.
- **Чистота схемы `tag_relations`:** перестановка PK в порядок `(username, tag_name)` сразу покрывает основной запрос по `username` без дублирующего индекса.

## Варианты

### Вариант A (выбран) — объединить в 2 таблицы с `relation_type`
- Плюсы: инвариант гарантирован PK в БД, нет deadlock при встречных и пакетных запросах, проще будущая задача `0015` (добавление `DELETE` для снятия связи).
- Минусы: разрушающее изменение схемы БД (локальную БД нужно пересоздать).

### Вариант B — оставить 4 таблицы и блокировать строки `users` в каноническом порядке
- Плюсы: схема БД не меняется.
- Минусы: инвариант держится только на коде; из-за списков в `PATCH /users/me` пришлось бы пред-блокировать всех целевых пользователей в `src/backend.py` в отсортированном порядке; `FOR UPDATE` на `users` конкурировал бы с `login`/`refresh` и реакциями.
- Почему не выбран: сложнее в поддержке и не даёт гарантии на уровне схемы БД.

## Последствия
- Внешний контракт API и ответы `GET /users/me` / `GET /articles` не меняются (влияние на клиента нулевое).
- Локальную БД разработчика необходимо пересоздать (миграций пока нет).
- В `decisions/0002-db-write-pattern-and-indexes.md` и `decisions/0014-feeds-rating-and-ignore-list.md` упоминания старых имён таблиц (`user_subscriptions`, `user_blacklist`, `tag_subscriptions`, `tag_blacklist`) носят исторический характер; при реализации `0015` и `communities` использовать `user_relations` / `tag_relations`.

## Условия пересмотра
- Если появятся метаданные, специфичные только для подписки или только для блокировки (например, уровень платной подписки или причина блокировки), может потребоваться вынесение таких атрибутов в отдельную таблицу.
