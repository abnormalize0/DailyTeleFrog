---
id: 0077
title: Расширить e2e-тесты гонок, soft-delete и безопасности аккаунта
areas: [tests]
date: 2026-12-02
---

# 0077. Расширить e2e-тесты гонок, `soft-delete` и безопасности аккаунта

## Проблема
Аудит тестового покрытия после Этапа 3 выявил ряд важных пробелов в `tests/routes/`:
1. **Гонки (`tests/routes/test_concurrency.py`):**
   - `test_users_post_same_username` (`lines 113-127`) передаёт одинаковые `username` и `email`; не проверяется параллельная регистрация с **разными `username`, но одинаковым `email`**;
   - нет e2e-теста гонки `POST /auth/logout` vs `POST /auth/refresh` с одним `refresh_token`;
   - нет e2e-теста параллельного двойного `DELETE /articles/{id}` и `DELETE /comments/{id}`.
2. **Soft-delete и границы ресурсов:**
   - `tests/routes/test_comments_item.py:131-184`: не проверяется `404` (а не `403`) для постороннего пользователя при `DELETE /comments/{id}` уже удалённого комментария и не проверяется исключение реакций удалённого комментария из рейтинга автора;
   - `tests/routes/test_users_me.py:412-421`: проверяется `author_preview == {"is_deleted": True}` у статьи, но не у комментария удалённого пользователя;
   - `tests/routes/test_articles_comments.py:90-109`: нет e2e-сценария ответа на комментарий из **другой статьи**.
3. **Безопасность и точность проверок:**
   - `tests/routes/test_users_me_password.py:41-64`: не проверяется отзыв `refresh_token` и отсутствие утечки `previous_password`/`new_password` в `read_server_log()`;
   - `tests/routes/test_users_me.py:103-111, 148-155, 197-205`: три ответа `GET /users/me` читают `.json()` без предварительного `assert_ok(answer)`.

## Что нужно сделать
1. Добавить перечисленные e2e-сценарии в соответствующие файлы `tests/routes/` (при правке существующих тестов согласовать `ALLOW_TEST_CHANGES_PATHS`).
2. Добавить `assert_ok(answer)` перед чтением `.json()` в `tests/routes/test_users_me.py`.

## Готово, когда
- Все перечисленные сценарии гонок, `soft-delete`, границ ресурсов и безопасности покрыты e2e-тестами.
- `make verify` и полный `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0077-expand-e2e-concurrency-and-soft-delete-tests`
- **Что сделано:**
  - В `tests/routes/test_concurrency.py` добавлены `test_users_post_same_email_different_usernames`, `test_auth_logout_blocks_refresh`, `test_auth_refresh_vs_logout` (детерминированные через `_run_ordered_race`) и `test_delete_resource_concurrent` (`articles`, `comments`).
  - В `tests/routes/test_comments_item.py` добавлен `test_comments_item_delete_hides_from_stranger_and_drops_rating`; в `src/db/tests/test_comment.py` — `test_delete_already_deleted_comment_returns_not_found_for_stranger`; исправлен баг в `src/db/comment.py::delete` (возвращать `404` вместо `403` постороннему на уже удалённом комментарии) и обновлён докстринг `src/api/routes/comments_item.py`.
  - В `src/api/routes/auth_logout.py` (`require_auth(session, lock_user=True)` + `session.rollback()`) и `src/backend.py::logout` (`rows.lock_user`) исправлена гонка `POST /auth/logout` vs `POST /auth/refresh`, выявленная на ревью (`REJECT` зафиксирован в `REJECT_LOG.md`, эскалация вынесена в `0080`).
  - В `tests/routes/test_users_me.py` добавлены `assert_ok(answer)` в `test_users_me_patch` и `test_users_me_delete_keeps_user_comment`; в `tests/routes/test_articles_comments.py` — `test_articles_comments_post_rejects_parent_from_other_article`; в `tests/routes/test_users_me_password.py` — `test_users_me_password_put_revokes_refresh_and_redacts_logs`.
- **Причины и решения:**
  - По `decisions/0005-soft-delete.md` у комментариев нет поля `author_preview` — комментарии удалённого пользователя остаются в статье и сохраняют `author_username`.
  - Блокировка строки пользователя (`FOR UPDATE`) в `POST /auth/logout` сериализует выход с `POST /auth/refresh` в едином порядке блокировок, исключая воскрешение разлогиненной сессии.
