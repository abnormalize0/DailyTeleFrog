---
id: 0024
title: Отдельные REST-эндпоинты для подписок и блокировок пользователей и тегов
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, db, users, subscriptions]
files: [server/src/db/scheme/article_tag.py, server/src/db/scheme/tag_relation.py, server/src/db/user.py, server/src/backend.py, server/src/api/schemas/users.py, server/src/api/schemas/tags.py, server/src/api/routes/users_me.py, server/src/api/routes/users_subscription.py, server/src/api/routes/users_blacklist.py, server/src/api/routes/tags_subscription.py, server/src/api/routes/tags_blacklist.py, server/openapi.json]
date: 2026-12-07
updated: 2026-12-14
superseded_by:
supersedes:
---

# 0024. Отдельные REST-эндпоинты для подписок и блокировок пользователей и тегов

## Правило для агента
- Управление подписками и блокировками пользователей выполняется через `PUT`/`DELETE /users/<username>/subscription` и `PUT`/`DELETE /users/<username>/blacklist`.
- Управление подписками и блокировками тегов выполняется через `PUT`/`DELETE /tags/subscription?tag=<tag>` и `PUT`/`DELETE /tags/blacklist?tag=<tag>` (`tag` — непустая строка до 64 символов без управляющих символов и без ведущих/хвостовых пробельных или невидимых символов, см. [0007](0007-input-rules.md)).
- `PATCH /users/me` отвечает исключительно за поля профиля (`nickname`, `avatar`, `description`); поля `sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` удалены.
- `PUT` идемпотентно устанавливает связь (снимая противоположную, если она была) и возвращает `204`; `DELETE` идемпотентно удаляет только указанный тип связи (не затрагивая противоположный) и возвращает `204`.

## Контекст
Задача `server/issues/done/0015-subscriptions-blacklists-rest-endpoints.md`. Ранее подписки и блокировки передавались в `PATCH /users/me` через `kebab-case` поля (`sub-tags`, `blocked-tags`, `sub-users`, `blocked-users`), которые смешивались с полями профиля и не позволяли снять подписку или блокировку, вернув нейтральное состояние.

## Решение
1. **Эндпоинты подписок и блокировок пользователей:**
   - `PUT /users/<username>/subscription` — оформить подписку (снимает блокировку, если была), ответ `204`.
   - `DELETE /users/<username>/subscription` — снять подписку (не трогает блокировку), ответ `204`.
   - `PUT /users/<username>/blacklist` — заблокировать пользователя (снимает подписку, если была), ответ `204`.
   - `DELETE /users/<username>/blacklist` — снять блокировку (не трогает подписку), ответ `204`.
   - Ошибки: `401` без валидного токена; `404 NotFound`, если целевой `username` не существует или мягко удалён (для обоих методов `PUT` и `DELETE`); `403 Forbidden` на `PUT` для самого себя (`DELETE` на самого себя идемпотентно возвращает `204`, как в реакциях на свои статьи/комментарии).
2. **Эндпоинты подписок и блокировок тегов:**
   - `PUT /tags/subscription?tag=<tag>` — подписаться на тег (снимает блокировку, если была), ответ `204`.
   - `DELETE /tags/subscription?tag=<tag>` — отписаться от тега (не трогает блокировку), ответ `204`.
   - `PUT /tags/blacklist?tag=<tag>` — заблокировать тег (снимает подписку, если была), ответ `204`.
   - `DELETE /tags/blacklist?tag=<tag>` — снять блокировку тега (не трогает подписку), ответ `204`.
   - Ошибки: `401` без валидного токена; `422 InvalidParameters`, если query-параметр `tag` отсутствует, пустой/невидимый, длиннее 64 символов, содержит управляющие символы или ведущие/хвостовые пробельные/невидимые символы (`x-no-edge-whitespace`, см. [0007](0007-input-rules.md)), либо переданы лишние параметры/тело.
3. **Уменьшение максимальной длины тега до 64 символов:**
   - Колонки `article_tags.tag_name` и `tag_relations.tag_name` сужены с `String(512)` до `String(64)`. Предел `TAG_MAX_LENGTH` в `src/api/schemas/base.py` берётся из колонки автоматически и действует на все эндпоинты, принимающие теги (`POST /articles`, `PUT`/`DELETE /tags/*`).
4. **Очистка `PATCH /users/me`:**
   - Поля `sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` удалены из `PATCH /users/me`.
   - `GET /users/me` без изменений продолжает отдавать `sub_tags`, `blocked_tags`, `sub_users`, `blocked_users`.

## Почему
- **Симметрия с реакциями (`decisions/0004`):** `PUT`/`DELETE /users/<username>/subscription|blacklist` повторяют паттерн `PUT`/`DELETE /articles/{id}/like|dislike` и органично ложатся на будущий публичный профиль `GET /users/{username}`.
- **`tag` в query-параметре:** теги допускают спецсимволы вроде `/` и `?` (например `"C/C++"`, `"action/rpg"`). Передача в path-сегменте создаёт проблемы с `%2F` в WSGI/Gunicorn/Nginx, а в query-параметре тег безопасно URL-кодируется и валидируется стандартным `StrictQueryModel`.
- **Точечное удаление по `relation_type`:** `DELETE .../subscription` удаляет только подписку, не затрагивая блокировку (и наоборот), сохраняя семантику независимых ресурсов.
- **Лимит 64 символа для тега:** достаточен для реальных тегов, делает URL с `?tag=...` компактным и уменьшает размер составного первичного ключа в MySQL.

## Варианты

### Вариант A (выбран) — `/users/<username>/subscription|blacklist` и `/tags/subscription|blacklist?tag=...`
- Плюсы: короткие URL в едином стиле с реакциями, поддержка любых символов в тегах без проблем `%2F`, полная валидация через Pydantic и OpenAPI.
- Минусы: клиент должен перейти с `PATCH /users/me` на новые эндпоинты и обрабатывать `404` вместо `422` для несуществующего пользователя.

### Вариант B — всё под `/users/me/...`
- Плюсы: все личные настройки в одном префиксе `/users/me/`.
- Минусы: длинные пути и имена модулей/тестов; оторвано от будущего `/users/{username}`.
- Почему не выбран: уступает по краткости и консистентности с `/articles/{id}/like`.

### Вариант C — `tag_name` в пути `/tags/<tag_name>/subscription` с запретом `/`
- Плюсы: внешняя симметрия с `/users/<username>/...`.
- Минусы: запрещает теги со слешем (`"C/C++"`, `"action/rpg"`) и требует аккуратного экранирования спецсимволов пути.
- Почему не выбран: query-параметр проще и не ограничивает пользовательские теги.

## Последствия
- **Клиент:**
  - Убрать отправку `sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` в `PATCH /users/me` (теперь сервер вернёт `422` как неизвестные поля).
  - Перевести подписки/блокировки пользователей на `PUT`/`DELETE /users/{username}/subscription` и `PUT`/`DELETE /users/{username}/blacklist` (несуществующий/удалённый пользователь теперь даёт `404`, а не `422`).
  - Перевести подписки/блокировки тегов на `PUT`/`DELETE /tags/subscription?tag=...` и `PUT`/`DELETE /tags/blacklist?tag=...`.
  - Учитывать новый лимит длины тега `64` символа (в т.ч. при создании статьи `POST /articles`).
- **БД:** локальную БД необходимо пересоздать из-за сужения `tag_name` с `String(512)` до `String(64)`.

## Что осталось сделать
- [x] Реализовать изменение схемы, `db`, `backend`, маршруты, OpenAPI и тесты в рамках `issues/0015`.

## Условия пересмотра
- Если появятся пакетные операции импорта/синхронизации десятков подписок за один запрос или метаданные подписки (уровни платной подписки).
