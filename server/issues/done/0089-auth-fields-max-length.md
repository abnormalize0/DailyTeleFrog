---
id: 0089
title: Добавить защитные ограничения max_length на поля auth и паролей
areas: [api, auth, users, tests]
date: 2026-12-08
---

# 0089. Добавить защитные ограничения `max_length` на поля auth и паролей

## Задача
Ограничить максимальную длину строковых входных полей в эндпоинтах аутентификации и проверки пароля, чтобы глобальный лимит `MAX_CONTENT_LENGTH = 20 MB` (введённый для `articles.body`) не позволял отправлять многомегабайтные `username`, `email`, `password` и `refresh_token` в `hashlib` и MySQL.

## Что известно
- В `src/api/shared.py` установлен глобальный лимит `MAX_CONTENT_LENGTH = 20 * 1024 * 1024` ради `Article.body` (`MEDIUMTEXT`, 16 МБ).
- При этом в `src/api/schemas/auth.py` (`AuthLoginPostRequest`: `username`, `email`, `password`; `AuthRefreshPostRequest` и `AuthLogoutPostRequest`: `refresh_token`) и в `src/api/schemas/users.py` (`UsersMeDeleteRequest.password`, `UsersMeEmailPutRequest.password`, `UsersMePasswordPutRequest.previous_password`) поле `max_length` не задано.
- Неавторизованный `POST /auth/login` или `POST /auth/refresh` принимает строку длиной до ~20 МБ и прогоняет её через UTF-8 кодирование, `hashlib` (`pbkdf2_hmac` / `sha256`) и SQL-запрос к MySQL.
- По `decisions/0007-input-rules.md` на входе осознанно не применяются форматные правила и `min_length` (чтобы не раскрывать политику паролей и не ломать вход для старых аккаунтов), но разумный защитный потолок (например, `1024`–`4096` символов) не нарушает этот принцип и не ломает легитимных пользователей (токены фиксированной длины 64 символа, пароли при регистрации до 128, `email` до 255, `username` до 32).

## Готово, когда
- В `src/api/schemas/auth.py` и `src/api/schemas/users.py` задан защитный `max_length` (и/или единая константа в `schemas/base.py`) для всех строковых полей логина, рефреша, логаута и проверки текущего пароля.
- Уточнение зафиксировано в `decisions/0007-input-rules.md`, перегенерирован `server/openapi.json` (`make openapi`).
- Добавлены негативные unit- и e2e-тесты на превышение защитного лимита (`422 /errors/validation` без обращения к БД/PBKDF2).
- `make verify` и полный `make test` проходят.

## Итог

- **Ветка:** `issue-0089-auth-fields-max-length`
- **Что сделано:**
  - В `src/api/schemas/base.py` добавлена константа `AUTH_FIELD_MAX_LENGTH = 1024`.
  - В `src/api/schemas/auth.py` (`AuthLoginPostRequest`: `username`, `email`, `password`; `AuthRefreshPostRequest.refresh_token`; `AuthLogoutPostRequest.refresh_token`) и `src/api/schemas/users.py` (`UsersMeDeleteRequest.password`, `UsersMeEmailPutRequest.password`, `UsersMePasswordPutRequest.previous_password`) добавлен `max_length=AUTH_FIELD_MAX_LENGTH`.
  - Перегенерирован `openapi.json` (`make openapi`) и обновлено правило в `decisions/0007-input-rules.md`.
  - Добавлены unit-тесты `src/api/tests/test_auth_max_length.py` и e2e-тест `tests/routes/test_auth_max_length.py`.
- **Причины и решения:**
  - При глобальном `MAX_CONTENT_LENGTH = 20 MB` (нужном для `articles.body`) отсутствие `max_length` на полях аутентификации позволяло передавать многомегабайтные строки в `hashlib` (`pbkdf2_hmac`/`sha256`) и MySQL.
  - Выбран единый защитный потолок `1024` символа без форматных правил и `min_length`: он с запасом перекрывает легитимные значения (`username` до 32, `password` до 128, `email` до 255, токены 64), не ломает вход старых аккаунтов и не раскрывает политику отдельных полей.
