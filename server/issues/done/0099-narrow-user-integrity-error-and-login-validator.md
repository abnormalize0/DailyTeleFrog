---
id: 0099
title: Фильтровать только MySQL 1062 в user.add_user/update_email и перенести XOR-валидацию логина в схему
areas: [api, db, auth, users, tests]
date: 2026-12-11
---

# 0099. Фильтровать только MySQL `1062` в `user.add_user`/`update_email` и перенести XOR-валидацию логина в схему

## Задача
1. В `src/db/user.py::add_user` и `update_email` перехватывать `IntegrityError` строго при коде MySQL `1062` (`rows.is_duplicate_entry_error`), пробрасывая прочие ошибки целостности БД наверх.
2. Перенести кросс-полевую проверку взаимоисключения `username`/`email` из `src/api/routes/auth_login.py` в `@model_validator` модели `AuthLoginPostRequest` (`src/api/schemas/auth.py`).

## Что известно
- В `src/db/user.py` (`add_user`, строки 182–188; `update_email`, строки 439–442) перехватывается голый `except IntegrityError:` без `rows.is_duplicate_entry_error(exc)` (в отличие от `src/db/rows.py:62-64` и `src/db/article.py:171-173`). Любой не-1062 сбой целостности (`NOT NULL 1048`, `CHECK 3819`, `FK 1452`) маскируется под `409 Conflict`.
- В `src/api/routes/auth_login.py` (строки 85–108) проверка «ровно одно из `username`/`email`» написана вручную в роуте, тогда как в `src/api/schemas/articles.py::ArticlesGetQuery` кросс-полевая валидация вынесена в `@model_validator`. Из-за этого прямой вызов `AuthLoginPostRequest.model_validate({"password": "x"})` проходит без ошибки, расходясь с `decisions/0025-native-pydantic-and-drop-options-schema.md`.
- Формат HTTP-ответа `422 /errors/validation` (текст `detail` и `errors` для `/username` и `/email`) в `POST /auth/login` должен остаться полностью обратно совместимым с существующими e2e-тестами.

## Готово, когда
- `user.add_user` и `user.update_email` проверяют `if not is_duplicate_entry_error(exc): raise` и не маскируют не-1062 `IntegrityError` под `409`.
- Взаимоисключение `username`/`email` проверяется в `AuthLoginPostRequest` (`@model_validator`), а ручная проверка в `api_auth_login_post` удалена без изменения внешнего контракта и текстов ошибок.
- Добавлены негативные unit-тесты на проброс не-1062 `IntegrityError` и на прямой `AuthLoginPostRequest.model_validate(...)` (оба поля заданы / ни одного не задано).
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0099-narrow-user-integrity-error-and-login-validator`
- **Что сделано:**
  - В `src/db/user.py::add_user` и `update_email` перехват `IntegrityError` сужен проверкой `if not is_duplicate_entry_error(exc): raise`, чтобы только MySQL `1062` (`ER_DUP_ENTRY`) маппился в `409 Conflict`.
  - В `src/api/schemas/auth.py::AuthLoginPostRequest` перенесена кросс-полевая XOR-проверка `username`/`email` в `@model_validator(mode="after")` (`_validate_login_identifier`) и добавлен `validation_detail(...)`; в `src/api/schemas/base.py::StrictBodyModel` и `src/api/validation.py::parse_body` добавлена поддержка доменного `detail` при `422`; ручная проверка в `src/api/routes/auth_login.py::api_auth_login_post` удалена.
  - Добавлены негативные unit-тесты в `src/db/tests/test_user.py` (`test_add_user_reraises_non_duplicate_integrity_error`, `test_update_email_reraises_non_duplicate_integrity_error`) и `src/api/tests/test_native_pydantic_validation.py` (`test_auth_login_request_enforces_username_email_xor`).
- **Причины и решения:**
  - Хук `StrictBodyModel.validation_detail(errors)` в `parse_body` позволил сохранить полную обратную совместимость HTTP 422 `detail` (`"User cannot log in with both username and email"` / `"User must log in with username or email"`) при переносе проверки из роута в `@model_validator`, без смены сигнатуры `validate_model` и без роут-специфичных условий в `validation.py`.
  - В unit-тестах `db/user.py` использовано нарушение FK MySQL `1452` внутри `session.no_autoflush`, так как `mysqlclient` маппит `1048` (`NOT NULL`) в `OperationalError`, а не в `IntegrityError`.
