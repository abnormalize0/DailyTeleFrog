---
id: 0029
title: Разделение GET /comments/{id} (полный ресурс) и GET /comments/{id}/data (выбранные поля)
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, db, comments]
files: [server/src/api/routes/comments_item.py, server/src/api/routes/comments_data.py, server/src/api/routes/__init__.py, server/src/api/schemas/comments.py, server/src/api/schemas/__init__.py, server/src/db/comment.py, server/openapi.json]
date: 2026-12-10
updated: 2026-12-14
superseded_by:
supersedes:
---

# 0029. Разделение `GET /comments/{id}` (полный ресурс) и `GET /comments/{id}/data` (выбранные поля)

## Правило для агента
`GET /comments/{id}` не принимает query-параметров и возвращает плоский объект комментария (`id`, `article_id`, `parent_id`, `is_deleted`, а для неудалённого комментария также `author_preview`, `text`, `creation_date`, `likes`, `dislikes`, `rating`, `is_liked`, `is_disliked`, без `answers`). Выборка отдельных динамических полей (`?requested_data=...`) живёт на `GET /comments/{id}/data` по симметрии с `GET /articles/{id}/data`.

## Контекст
При создании комментария `POST /articles/{id}/comments` возвращает `201 Created` с заголовком `Location: /comments/{id}`. Однако `GET /comments/{id}` работал как точечный `/data`-эндпоинт: требовал обязательный `?requested_data=...` и не отдавал `text`, `author_preview`, `article_id` и `parent_id`. Получить сам комментарий по URL из `Location` было невозможно, а маршруты комментариев расходились по структуре со статьями (`GET /articles/{id}` + `GET /articles/{id}/data`).

## Решение
1. **`GET /comments/{id}` — полный ресурс комментария (без query-параметров, `optional_auth`):**
   - Для активного комментария возвращает `200 OK` и плоский JSON-объект:
     `id`, `article_id`, `parent_id` (`-1` для корневого комментария), `is_deleted: false`, `author_preview` (`AuthorPreview` или `{"is_deleted": true}` для удалённого аккаунта автора), `text`, `creation_date` (мс с 1970 года), `likes`, `dislikes`, `rating` (`likes - dislikes`), `is_liked`, `is_disliked` (для гостей оба `false`).
   - Поле `answers` не включается: одиночный ресурс не выгружает поддерево ответов (для дерева используется `GET /articles/{id}`).
   - Для мягко удалённого комментария (при неудалённой статье) возвращает `200 OK` и обезличенную структурную заглушку `{id, article_id, parent_id, is_deleted: true}` без `author_preview`, `text`, `creation_date` и реакций (уточняет [0005](0005-soft-delete.md)).
   - Для несуществующего комментария и комментария удалённой статьи возвращает `404 /errors/not-found`.
2. **`GET /comments/{id}/data?requested_data=...` — выбранные динамические поля (`optional_auth`):**
   - Переносит прежнюю функциональность `backend.get_comment_data` на симметричный `GET /articles/{id}/data` путь.
   - Принимает обязательный `requested_data` (`likes`, `dislikes`, `rating`, `creation_date`, `is_liked`, `is_disliked`), для удалённого комментария отдаёт `{"is_deleted": true}`, для несуществующего или принадлежащего удалённой статье — `404 /errors/not-found`.

## Почему
- Восстанавливает REST-инвариант ([0004](0004-rest-api.md)): URL из `Location: /comments/{id}` напрямую читает созданный ресурс.
- Выравнивает структуру API со статьями (`/{resource}/{id}` и `/{resource}/{id}/data`).
- Сохраняет чистую, однозначную схему ответа каждого эндпоинта в OpenAPI ([0025](0025-native-pydantic-and-drop-options-schema.md)) без полиморфного поведения одного URL в зависимости от наличия query-параметра.

## Варианты

### Вариант A (выбран): разделить на `GET /comments/{id}` и `GET /comments/{id}/data` (плоский объект + структурная заглушка)
- Плюсы: полная симметрия с `/articles/{id}` и `/articles/{id}/data`, строгие OpenAPI-схемы, клиент сразу получает `article_id`/`parent_id` даже для заглушки удалённого комментария.
- Минусы: ломающее изменение для прежнего вызова `GET /comments/{id}?requested_data=...` (требует перевода вызовов на `/comments/{id}/data`); небольшое отличие от обёртки `{"article": {...}}` в `GET /articles/{id}`.

### Вариант B: оставить один маршрут `GET /comments/{id}` с опциональным `requested_data`
- Плюсы: обратная совместимость для `GET /comments/{id}?requested_data=...`.
- Минусы: нарушает симметрию с `/articles/{id}/data`, смешивает два разных ответа на одном URL и размывает OpenAPI-схему.
- Почему не выбран: усложняет контракт и клиентскую типизацию.

### Вариант C: обёртка `{"comment": {...}}` и заглушка `{"is_deleted": true}`
- Плюсы: буквальная симметрия с `{"article": {...}}`.
- Минусы: лишний уровень вложенности в JSON (в отличие от остальных REST-ручек) и потеря `article_id`/`parent_id` на заглушке.
- Почему не выбран: плоский объект проще и информативнее для клиента.

## Примеры
Запрос по адресу из `Location`:
```http
GET /comments/42
```

Ответ `200 OK` (активный комментарий):
```json
{
  "id": 42,
  "article_id": 7,
  "parent_id": -1,
  "is_deleted": false,
  "author_preview": {
    "avatar": "",
    "nickname": "Frog",
    "description": "",
    "username": "frog",
    "is_deleted": false
  },
  "text": "Отличная статья!",
  "creation_date": 1733673600000,
  "likes": 3,
  "dislikes": 1,
  "rating": 2,
  "is_liked": false,
  "is_disliked": false
}
```

Ответ `200 OK` (удалённый комментарий):
```json
{
  "id": 42,
  "article_id": 7,
  "parent_id": -1,
  "is_deleted": true
}
```

Точечный запрос счётчиков:
```http
GET /comments/42/data?requested_data=likes&requested_data=rating
```

## Последствия
Изменения для клиентской части (`client/`):
- Все прежние вызовы `GET /comments/{id}?requested_data=...` нужно перевести на `GET /comments/{id}/data?requested_data=...`.
- Для чтения полной карточки комментария (в том числе по `Location` после `POST /articles/{id}/comments`) использовать `GET /comments/{id}` без query-параметров; проверять `is_deleted` (у заглушки присутствуют только `id`, `article_id`, `parent_id`, `is_deleted: true`) и `author_preview.is_deleted`.

## Что осталось сделать
- [x] Добавить `db.comment.get`, обновить `src/api/schemas/comments.py`, `src/api/routes/comments_item.py` и добавить `src/api/routes/comments_data.py`.
- [x] Перегенерировать `server/openapi.json` и обновить/добавить unit- и e2e-тесты.

## Условия пересмотра
- Если в будущем понадобится отдавать вместе с одиночным комментарием непосредственных детей или превью родительского комментария (например, для уведомлений).
