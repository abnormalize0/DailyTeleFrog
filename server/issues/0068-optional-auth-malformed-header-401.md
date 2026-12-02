---
id: 0068
title: Возвращать 401 в optional_auth при неверном или пустом заголовке Authorization
areas: [api, auth, tests]
date: 2026-12-02
---

# 0068. Возвращать `401` в `optional_auth` при неверном или пустом заголовке `Authorization`

## Проблема
В `src/api/shared.py:64-70, 89-99` (`get_bearer_token`, `optional_auth`) допущен тихий фолбэк: если клиент передал `Authorization: Bearer ` (пустой токен), `Authorization: Basic ...` или `Authorization: <мусор>`, `get_bearer_token()` возвращает `""`, а `optional_auth` при `not token` молча возвращает `(None, None)` и выполняет запрос как анонимный (`200 OK`) вместо `401 /errors/invalid-token`.

Это противоречит докстрингам `GET /articles`, `GET /articles/{id}`, `GET /articles/{id}/data`, `GET /comments/{id}` («если заголовок Authorization передан, но токен не найден или истёк — 401») и запрету тихих фолбэков в `ARCH_INVARIANTS.md`.

## Что нужно сделать
1. В `optional_auth` (`src/api/shared.py`) проверять наличие заголовка `"Authorization" in request.headers` до извлечения Bearer-токена.
2. Если заголовок `Authorization` присутствует, но имеет неверный формат или пустой токен, возвращать `401 InvalidToken` (без тихого перехода в анонимный режим).
3. Покрыть unit- и e2e-тестами случаи: заголовок отсутствует (`200`), `Authorization: Bearer ` (`401`), `Authorization: Basic ...` (`401`), `Authorization: invalid` (`401`).

## Готово, когда
- Любой некорректный или пустой заголовок `Authorization` на эндпоинтах с `optional_auth` возвращает `401 /errors/invalid-token`.
- Запросы без заголовка `Authorization` продолжают работать как анонимные.
- `make verify` и полный `make test` проходят без ошибок.
