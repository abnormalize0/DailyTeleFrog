---
id: 0130
title: Отразить выбор единственного идентификатора логина в OpenAPI
areas: [api, auth, tests]
date: 2026-12-15
priority: P1
audit: "0120"
findings: [AUD-009]
---

# 0130. Отразить выбор единственного идентификатора логина в OpenAPI

## Цель

Согласовать схему `POST /auth/login` с проверкой Pydantic из #99.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P1 · AUD-009.

`src/api/schemas/auth.py:23–74` требует один непустой идентификатор. В `openapi.json` обязателен только `password`. Отсутствие идентификатора и одновременное наличие двух полей проходят по опубликованной схеме, сервер возвращает 422.

## Инварианты

Опубликованная схема допускает ровно те сочетания идентификаторов, которые принимает валидатор до проверки пароля.

## Первопричина

Межполевая проверка `AuthLoginPostRequest` работает при создании модели, но не представлена в генерируемом описании свойств и обязательных ключей.

## Область изменений

`src/api/schemas/auth.py`, `api_auth_login_post`, генератор OpenAPI, реестр, статическая и HTTP-версии схемы. Сопоставить тесты нативной валидации и контрактные тесты. ADR 0004, 0007, 0011 и 0025.

## Ограничения

Сохранить проверку наличия ключей, действующие границы и обработку неверных учётных данных. Не вводить ручную вторую проверку в маршруте.

## Контракт API

`POST /auth/login` требует password и один непустой идентификатор. Корректируется машиночитаемое описание для клиентов. Поведение 200, 401 и 422 не меняется.

## Критерии приёмки

- [x] AC-01 (AUD-009). Схема и валидатор совпадают для одного непустого username или email, отсутствия обоих, единственного пустого значения и двух ключей, даже если один пуст.
- [x] AC-02 (AUD-009). После `make openapi` обе публикации согласованы с реестром, успешный вход работает в обоих вариантах, тексты и указатели ошибок сохранены.

## Проверочные сценарии

- AC-01. Прогнать одну таблицу допустимых и недопустимых JSON-тел по опубликованной схеме и серверной модели. Для каждой строки сравнить принятие или отклонение до обращения к БД.
- AC-02. Через e2e проверить оба способа входа, 422 с указателями для нарушений и 401 для валидной формы с неверным паролем. Сравнить статический файл и `GET /openapi.json`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0130-openapi-login-identifier`.
- **Что сделано** — добавлен `__get_pydantic_json_schema__` в `src/api/schemas/auth.py::AuthLoginPostRequest` (убирает противоречивый `"default": ""` у `username`/`email` и добавляет `oneOf` с взаимным `not: {"required": [...]}` и `minLength: 1` для ровно одного непустого идентификатора), перегенерирован `openapi.json` через `make openapi`, добавлен контрактный тест `src/api/tests/test_openapi.py::test_auth_login_openapi_schema_matches_validator` с единой таблицей допустимых и недопустимых JSON-тел.
- **Причины и решения** — межполевая проверка `_validate_login_identifier` в Pydantic v2 не транслируется автоматически в JSON Schema; `minLength: 1` размещён внутри веток `oneOf`, а не в верхних `properties`, чтобы сохранить совместимость с ADR 0007 (без форматных ограничений в верхних свойствах) и с `tests/helpers.py::check_endpoint_structure("/auth/login", "post")`. Рантайм-валидация, тексты ошибок, указатели `errors` и `default=""` на полях модели не менялись.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/api/tests/test_openapi.py::test_auth_login_openapi_schema_matches_validator` (прогон 24 допустимых и недопустимых JSON-тел по `GET /openapi.json` и `AuthLoginPostRequest`), `src/api/tests/test_native_pydantic_validation.py::test_auth_login_request_enforces_username_email_xor` — PASS | PASS |
| AC-02 | `make openapi`, `src/api/tests/test_openapi.py::test_openapi_spec_matches_committed_file`, `tests/routes/test_openapi.py::test_openapi_get`, `tests/routes/test_auth_login.py::test_auth_login_post` и `test_auth_login_timing_equalized` (в составе `make verify` и полного `make test`: 141 e2e + все unit PASSED) — PASS | PASS |

**Проверенные аналогичные места** — `src/api/schemas/auth.py` (`AuthRefreshPostRequest`, `AuthLogoutPostRequest` — одно обязательное поле), `src/api/schemas/users.py` (`UsersPostRequest`, `UsersMePatchRequest` — пустые значения и `{}` легитимны по контракту), `src/api/schemas/articles.py` (`ArticlesGetQuery` — диапазоны и курсор в query-параметрах, взаимоисключающих ключей нет).
