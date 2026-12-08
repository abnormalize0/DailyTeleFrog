---
id: 0088
title: Привести GET /comments/{id} в соответствие с Location и симметрией /articles/{id}
areas: [api, db, comments, tests]
date: 2026-12-08
---

# 0088. Привести `GET /comments/{id}` в соответствие с `Location` и симметрией `/articles/{id}`

## Задача
Устранить контраст между заголовком `Location: /comments/{id}` при создании комментария (`POST /articles/{id}/comments`) и фактическим поведением `GET /comments/{id}`, которое сейчас работает как точечный `/data`-эндпоинт и не возвращает сам комментарий (`text`, автора, `article_id`, `parent_id`).

## Что известно
- `POST /articles/{id}/comments` (`src/api/routes/articles_comments.py`) отдаёт `201 Created` с `Location: /comments/{comment_id}`.
- Для статей ресурсы разделены чисто: `GET /articles/{id}` возвращает полный ресурс статьи, а `GET /articles/{id}/data?requested_data=...` — выбранные динамические поля.
- Для комментариев `GET /comments/{id}` (`src/api/routes/comments_item.py`, `src/backend.py::get_comment_data`) требует обязательный `?requested_data=...` и допускает только `likes`, `dislikes`, `rating`, `creation_date`, `is_liked`, `is_disliked` — получить сам комментарий по URL из `Location` нельзя.
- Перед реализацией провести короткий grill по контракту: разделить на `GET /comments/{id}` (полный комментарий с `author_preview` / заглушкой `is_deleted: true` по аналогии с `0084`) + `GET /comments/{id}/data?requested_data=...` либо сделать `GET /comments/{id}` без `requested_data` возвращающим полную карточку комментария.

## Готово, когда
- Решение по контракту `GET /comments/{id}` зафиксировано в `decisions/` (с описанием изменений для клиента).
- По адресу из `Location: /comments/{id}` можно прочитать полный ресурс комментария (а для удалённого комментария — обезличенную заглушку `is_deleted: true`, без раскрытия автора и текста; для комментария удалённой статьи — `404`).
- Обновлены схемы в `src/api/schemas/comments.py`, маршруты и `src/api/registry.py`, перегенерирован `server/openapi.json` (`make openapi`).
- Добавлены/обновлены unit- и e2e-тесты (включая проверку перехода по `Location` из `POST /articles/{id}/comments`, удалённого комментария, комментария от удалённого автора и комментария удалённой статьи).
- `make verify` и полный `make test` проходят.
