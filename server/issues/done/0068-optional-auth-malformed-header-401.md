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

## Итог

- **Ветка:** `issue-0068-optional-auth-malformed-header-401`
- **Что сделано:**
  - В `src/api/shared.py::optional_auth` добавлена проверка `"Authorization" not in request.headers` до вызова `get_bearer_token()`; если заголовок передан, но пустой или имеет неверный формат, возвращается `401 /errors/invalid-token` (`Missing or invalid token`) через `error_response`.
  - В `src/api/tests/test_shared.py` добавлен параметризованный unit-тест `test_optional_auth_rejects_malformed_or_empty_header` (`""`, `"Bearer"`, `"Bearer "`, `"Basic abc"`, `"bearer abc"`, `"invalid"`).
  - В `tests/routes/test_errors.py` добавлен e2e-тест `test_optional_auth_malformed_authorization_header`, проверяющий все 4 эндпоинта с `optional_auth` (`GET /articles`, `GET /articles/{id}`, `GET /articles/{id}/data`, `GET /comments/{id}`): `200` без заголовка и `401 /errors/invalid-token` при пустом или некорректном заголовке `Authorization`.
- **Причины и решения:** корневая причина — `optional_auth` опиралась только на пустоту строки из `get_bearer_token()`, из-за чего отсутствующий заголовок и заголовок неверного формата (`Bearer `, `Basic ...`, мусор) не различались и давали тихий фолбэк в анонимный доступ. Проверка присутствия заголовка на входе в `optional_auth` (регистронезависимая через `request.headers`) устраняет фолбэк без лишнего обращения к БД при невалидном формате.
