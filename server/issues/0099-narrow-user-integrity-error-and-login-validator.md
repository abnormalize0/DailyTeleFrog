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
