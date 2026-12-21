---
id: 0021
title: Единые таблицы связей user_relations и tag_relations вместо раздельных таблиц подписок и блокировок
status: accepted
implementation: done
scope: [backend]
areas: [db, users, subscriptions]
files: [server/src/db/scheme/base.py, server/src/db/scheme/user_relation.py, server/src/db/scheme/tag_relation.py, server/src/db/scheme/__init__.py, server/src/db/user.py, server/src/db/article_feed.py, server/src/backend.py, server/src/db/tests/test_canonical_relation_types.py]
date: 2026-12-01
updated: 2026-12-21
superseded_by:
supersedes:
---

# 0021. Единые таблицы связей `user_relations` и `tag_relations`

## Правило для агента
- Взаимоисключающие подписки и блокировки пользователей и тегов хранятся в единых таблицах `user_relations` и `tag_relations` с колонкой `relation_type` (`String(16, collation="utf8mb4_0900_bin")`, `RelationType.SUBSCRIPTION` / `RelationType.BLACKLIST`) и `CHECK`-ограничением в MySQL.
- Бинарное `NO PAD` сравнение `utf8mb4_0900_bin` задаётся только на колонке `relation_type` (глобальный collation `utf8mb4_0900_ai_ci` для `username`, `target_username` и `tag_name` не меняется), чтобы `CHECK` отклонял неканонические варианты регистра, диакритики и хвостовых пробелов.
- Запись и переключение состояния выполняются одним атомарным `INSERT ... ON DUPLICATE KEY UPDATE relation_type = ...` (`_set_user_relation`, `_set_tag_relation` в `src/db/user.py`) без отдельной таблицы на каждый тип связи и без `X-lock` на таблице `users`.
- Парное чтение подписок и блокировок (`_get_relation_pair`, `get_user_relations`, `get_tag_relations`) выполняется одним `SELECT` (единый MVCC-снимок под `READ COMMITTED`) с классификацией `relation_type` на стороне SQL, без регистрозависимого ветвления по строкам в Python.

## Контекст
Задача `server/issues/done/0009-subscription-blacklist-race.md`. Ранее подписки и блокировки хранились в четырёх отдельных таблицах (`user_subscriptions`, `user_blacklist`, `tag_subscriptions`, `tag_blacklist`). При параллельных `PATCH /users/me` под `READ COMMITTED` транзакции не видели незакоммиченную вставку в противоположной таблице, из-за чего один и тот же пользователь или тег оказывался одновременно и в подписках, и в чёрном списке.

В `decisions/0009-api-atomicity.md` было зафиксировано условие пересмотра для раздельных таблиц: при появлении других взаимоисключающих связей стоит рассмотреть объединение в единую таблицу с полем типа.

## Решение
1. Заменить 4 таблицы на 2:
   - `user_relations` (`src/db/scheme/user_relation.py`): составной PK `(username, target_username)`, `index=True` на `target_username`, `relation_type: String(16, collation="utf8mb4_0900_bin")` с `CheckConstraint` (`ck_user_relations_type`) по `RelationType`.
   - `tag_relations` (`src/db/scheme/tag_relation.py`): составной PK `(username, tag_name)` (лидирует `username`, поэтому отдельный индекс на `username` больше не нужен), `relation_type: String(16, collation="utf8mb4_0900_bin")` с `CheckConstraint` (`ck_tag_relations_type`) по `RelationType`.
2. Общий `RelationType(str, Enum)` объявлен в `src/db/scheme/base.py`.
3. В `src/db/user.py` (`_set_user_relation`, `_set_tag_relation`) переключение выполняется одним `INSERT ... ON DUPLICATE KEY UPDATE`. Изначально для `user_relations` сохранялся `FOR SHARE` на `target_username` в `users` до записи связи, чтобы выровнять порядок блокировок с `user.delete` (`users` → `user_relations`) и не сохранять связь на удаляемый аккаунт.
4. Изначально для пакетных и многополевых `PATCH /users/me` (`src/backend.py::update_user_info`) вызывалась `rows.lock_user_and_targets`, которая до любых изменений блокировала владельца (`FOR UPDATE`) и всех целевых пользователей (`FOR SHARE`) в каноническом порядке `ORDER BY username ASC` (по таблице `users`). Это сериализовало параллельные `PATCH /users/me` одного пользователя и исключало AB-BA дедлоки как между полями профиля, тегами и списками пользователей, так и при встречных запросах `A -> B` и `B -> A`.
5. Выборка в `src/db/user.py` (`_get_user_list_field`, `_get_relation_pair`) и `src/db/article_feed.py` (`apply_exclude_filters`) сравнивает `relation_type` на стороне SQL. Парные чтения `get_user_relations` и `get_tag_relations` выполняют один `SELECT` с SQL-предикатами классификации (`type_column == RelationType.SUBSCRIPTION.value`, `type_column == RelationType.BLACKLIST.value`), гарантируя единый MVCC-снимок под `READ COMMITTED` и согласованность с одиночными фильтрами.

> [!NOTE]
> **Актуализация после [0019](0019-accepted-risks-and-open-backlog.md) (§1.1) и [0024](0024-subscriptions-and-blacklists-rest-api.md):** ядро решения (`user_relations`, `tag_relations`, `RelationType`, `CheckConstraint` и атомарный `INSERT ... ON DUPLICATE KEY UPDATE`) действует без изменений. При этом:
> - `FOR SHARE` в `_set_user_relation` снят — контентные операции работают на `READ COMMITTED` и ограничениях схемы MySQL без блокировок строк `users` (`0019`, §1.1);
> - поля `sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` вынесены из `PATCH /users/me` в отдельные одиночные эндпоинты `PUT`/`DELETE /users/<username>/subscription|blacklist` и `/tags/subscription|blacklist` (`0024`), а функция `rows.lock_user_and_targets` удалена из `src/db/rows.py`.

## Почему
- **Гарантия на уровне БД:** составной PK `(username, target_username)` / `(username, tag_name)` и `CHECK` делают одновременное существование подписки и блокировки физически невозможным при любом уровне изоляции.
- **Отсутствие deadlock:** единый линейный порядок блокировки строк `users` (`ORDER BY username ASC`) в `rows.lock_user_and_targets` исключал циклы блокировок при пакетных `PATCH /users/me` *(историческое обоснование; после выноса связей в одиночные эндпоинты в [0024](0024-subscriptions-and-blacklists-rest-api.md) и снятия контентных блокировок в [0019](0019-accepted-risks-and-open-backlog.md) §1.1 функция удалена)*.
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
- На момент внедрения внешний контракт API и ответы `GET /users/me` / `GET /articles` не менялись; позднее управление подписками и блокировками вынесено из `PATCH /users/me` в отдельные REST-эндпоинты в [0024](0024-subscriptions-and-blacklists-rest-api.md). Введение бинарной collation `utf8mb4_0900_bin` на `relation_type` и SQL-классификации в `_get_relation_pair` не меняет внешний HTTP-контракт API и OpenAPI — изменений на клиенте не требуется.
- Локальную БД разработчика необходимо пересоздать (миграций пока нет). При обновлении существующей БД на месте (`ALTER TABLE user_relations MODIFY COLUMN relation_type VARCHAR(16) COLLATE utf8mb4_0900_bin NOT NULL` и аналогично для `tag_relations`) предварительно нужно нормализовать возможные неканонические значения (`UPDATE user_relations SET relation_type = 'subscription' WHERE relation_type = 'subscription'`, аналогично для `'blacklist'` и таблицы `tag_relations`), иначе существующая неканоническая строка нарушит `CHECK`. До выполнения `ALTER TABLE` все читатели (одиночные, парные и `article.feed_get`) уже согласованно интерпретируют существующие строки на стороне SQL.
- В `decisions/0002-db-write-pattern-and-indexes.md` и `decisions/0014-feeds-rating-and-ignore-list.md` упоминания старых имён таблиц (`user_subscriptions`, `user_blacklist`, `tag_subscriptions`, `tag_blacklist`) носят исторический характер; для подписок/блокировок и будущих `communities` используются `user_relations` / `tag_relations` (задача `server/issues/done/0015-subscriptions-blacklists-rest-endpoints.md` выполнена в [0024](0024-subscriptions-and-blacklists-rest-api.md)).

## Условия пересмотра
- Если появятся метаданные, специфичные только для подписки или только для блокировки (например, уровень платной подписки или причина блокировки), может потребоваться вынесение таких атрибутов в отдельную таблицу.
