---
id: 0107
title: Взять lock_user=True в PATCH /users/me и закрыть пробелы Auth-гонок
areas: [api, auth, db, users, tests]
date: 2026-12-14
---

# 0107. Взять `lock_user=True` в `PATCH /users/me` и закрыть пробелы Auth-гонок

## Задача
Устранить `S → X` deadlock (`ER_LOCK_DEADLOCK 1213` → HTTP `500`), мутацию мягко удалённого аккаунта / обход отзыва токенов (`204`) и потерю записей `user_name_history` в `PATCH /users/me`, а также довести до конца проверки в `tests/routes/test_concurrency.py` (`assert_error` в `_send_together`, гарантированный `join()` потоков в `_run_ordered_race` и недостающие сценарии контура Auth).

## Что известно
- `src/api/routes/users_me.py:173-178` (`api_users_me_patch`) — единственная аккаунт-мутирующая ручка, вызывающая `require_auth(session)` **без `lock_user=True`** (и без `session.rollback()` при `auth_error`), в отличие от `DELETE /users/me`, `PUT /users/me/email`, `PUT /users/me/password`, `POST /auth/logout`, `POST /auth/logout-all` и `POST /auth/refresh`.
- Это порождает три воспроизводимых дефекта в контуре безопасности аккаунта (`decisions/0019` §1.1.2):
  1. **Deadlock `1213` (`500`):** `user.update_nickname` (`src/db/user.py:474-480`) сначала делает `rows.add_if_missing(session, scheme.UserNameHistory, ...)` (`INSERT INTO user_name_history`, FK на `users.username` берёт **S-lock** на строку `users(username)`), а затем `UPDATE users SET nickname = ...` запрашивает повышение **S → X**. Если в этом окне параллельная Auth-ручка вызывает `rows.lock_user(session, username)` (`SELECT ... FOR UPDATE`), InnoDB получает цикл ожидания и откатывает одну из транзакций с `1213` (`500 /errors/internal-error`).
  2. **Мутация мягко удалённого аккаунта и обход отзыва токенов:** пока `DELETE /users/me` / `PUT /users/me/password` держит `FOR UPDATE` (во время PBKDF2) или `POST /auth/logout-all` / `POST /auth/logout` отзывает токены, параллельный `PATCH /users/me` проходит неблокирующие `require_auth` и `_get_active_user`, ждёт на `UPDATE users` и после коммита удаления/отзыва обновляет строку удалённого пользователя (`204`), либо при 2+ полях отдаёт незадокументированный `404 NotFound` вместо `401 /errors/invalid-token`.
  3. **Потеря `user_name_history`:** два параллельных `PATCH /users/me` (`v0 → v1` и `v0 → v2`) оба читают `user.nickname == "v0"`, второй подавляет дубликат `"v0"` и перезаписывает `"v1"` → `"v2"`, теряя подтверждённый (`204`) `"v1"` из истории.
- В `tests/routes/test_concurrency.py`:
  - `_send_together` (`:31-66`) сохраняет только `.status_code`, поэтому `test_users_post_same_username` (`:69-83`), `test_users_me_email_put_same_email` (`:86-102`) и `test_users_post_same_email_different_usernames` (`:537-554`) не проверяют Problem Details (`assert_error`), а `test_users_post_same_username` не проверяет `read_all_rows()["users"]`.
  - `_run_ordered_race` (`:234-269`) держит `first_thread.join` / `second_thread.join` (`:264-265`) вне `finally:`: при `pytest.fail` на `:248`/`:257` потоки остаются живы во время teardown фикстуры `server`.
  - Не покрыты гонки `PATCH /users/me` (в обе стороны с Auth `FOR UPDATE`, с `DELETE /users/me` / `logout-all` / `logout` / `change_password` и параллельные смены `nickname`), `PUT /users/me/password` → `DELETE /users/me` / `PUT /users/me/email`, `DELETE /users/me` → `PUT /users/me/email` и обратное направление `POST /auth/login` (по `email`, `FOR SHARE`) → `PUT /users/me/email`.
- Правка существующего `tests/routes/test_concurrency.py` потребует согласования `ALLOW_TEST_CHANGES_PATHS`.

## Готово, когда
- До правки `src/` воспроизведена Red-фаза TDD детерминированным тестом в `tests/routes/test_concurrency.py` (дедлок `1213` / мутация удалённого аккаунта в `PATCH /users/me`).
- В `src/api/routes/users_me.py::api_users_me_patch` используется `require_auth(session, lock_user=True)` с `session.rollback()` при `auth_error`; актуализирован докстринг `src/db/rows.py::lock_user`.
- `_send_together` возвращает ответы для проверки Problem Details через `assert_error` (в т.ч. проверку `read_all_rows()["users"]` в `test_users_post_same_username`), `_run_ordered_race` гарантированно джойнит потоки в `finally:`, добавлены недостающие детерминированные Auth-тесты конкурентности.
- `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` проходят.
