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
