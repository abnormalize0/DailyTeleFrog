---
id: 0096
title: Починить проверки в tests/routes/test_concurrency.py и дозакрыть Auth-гонки
areas: [auth, tests]
date: 2026-12-11
---

# 0096. Починить проверки в `tests/routes/test_concurrency.py` и дозакрыть Auth-гонки

## Задача
Устранить ложно-надёжные проверки в `tests/routes/test_concurrency.py` и закрыть пробелы в e2e-тестах конкурентности контура Auth и безопасности аккаунта (в строгих рамках `decisions/0019-accepted-risks-and-open-backlog.md`, §1.1.2).

## Что известно
- В `tests/routes/test_concurrency.py::test_auth_refresh_same_token` (строка 299) стоит `assert tokens[0].token != refresh_token`: после перехода на SHA-256 хеши токенов в БД (`0012`) колонка `refresh_tokens.token` хранит хеш, а `refresh_token` — сырой токен, поэтому проверка всегда `True`.
- В `tests/routes/test_concurrency.py::_run_ordered_race` (строки 268–273) результат `_wait_for_processlist(...)` для второго потока игнорируется (в отличие от первого потока на строках 259–266): если второй запрос завершился раньше блокировки `FOR UPDATE`/`FOR SHARE`, тест молча проходит без доказательства сериализации.
- В `test_auth_refresh_same_token` (строка 287) используется `_delay_write(..., 0.2)` (`SLEEP(0.2)`) вместо детерминированного `GET_LOCK`.
- В строках 417, 455, 489, 508, 535, 584 проверяется только `resp.status_code == 401` без `assert_error(...)` (не валидируются `application/problem+json`, `type` и `detail`).
- Отсутствуют e2e-тесты гонок:
  - `POST /auth/logout-all` / `DELETE /users/me` против `PUT /users/me/password`;
  - `POST /auth/logout` против `DELETE /users/me`, `PUT /users/me/password`, `PUT /users/me/email`;
  - кросс-ручечная гонка уникальности email (`POST /users` vs `PUT /users/me/email`).
- Правка существующего теста требует согласования `ALLOW_TEST_CHANGES_PATHS="tests/routes/test_concurrency.py"`.

## Готово, когда
- В `test_auth_refresh_same_token` ротация проверяется против `hashlib.sha256(refresh_token.encode()).hexdigest()`, а `SLEEP(0.2)` заменён на детерминированный `GET_LOCK`.
- В `_run_ordered_race` результат `_wait_for_processlist` для второго потока проверяется явно (`pytest.fail(...)` при `False`).
- Проверки `401` переведены на `assert_error(...)`.
- Добавлены детерминированные e2e-тесты для указанных недостающих Auth-гонок.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0096-fix-auth-concurrency-tests-and-cover-gaps`
- **Что сделано:**
  - В `tests/routes/test_concurrency.py::_run_ordered_race` добавлена явная проверка результата `_wait_for_processlist(...)` для второго потока (`pytest.fail(...)` при `False`) и параметр `timing: str = "BEFORE"` для поддержки `AFTER`-триггеров.
  - В `test_auth_refresh_same_token` заменён ненадёжный `SLEEP(0.2)` (`_delay_write`, удалён как неиспользуемый) на детерминированный `GET_LOCK` через `_run_ordered_race`, а ротация токена проверяется против SHA-256 хешей старого и нового `refresh_token` и через `assert_error` на `401`.
  - Все 6 голых проверок `status_code == 401` переведены на `assert_error(...)` (`invalid-token` / `invalid-credentials`).
  - Добавлены детерминированные e2e-тесты недостающих Auth-гонок: `test_revocation_blocks_change_password` (`logout_all`/`delete_user` vs `PUT /users/me/password`), `test_auth_logout_blocks_account_mutation` (`POST /auth/logout` vs `DELETE /users/me`, `PUT /users/me/password`, `PUT /users/me/email`) и `test_users_post_vs_change_email_same_email` (`POST /users` vs `PUT /users/me/email` в обоих направлениях).
- **Причины и решения:**
  - Для кросс-ручечной гонки уникальности email (`POST /users` vs `PUT /users/me/email`) использованы `AFTER`-триггеры в `_run_ordered_race`: в MySQL `BEFORE`-триггер срабатывает до захвата блокировки уникального индекса `email`, поэтому только `AFTER`-триггер гарантирует, что вторая транзакция упрётся в блокировку индекса и дойдёт до ветки `IntegrityError`. В направлении `change_email -> register` это подтверждает возврат общего текста конфликта `"Username or email is already taken"` из `db/user.py::add_user`.
