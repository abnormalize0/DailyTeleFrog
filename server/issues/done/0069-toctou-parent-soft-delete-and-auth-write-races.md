---
id: 0069
title: Закрыть TOCTOU при записи в удалённого родителя и гонки отзыва токена при записи
areas: [db, api, auth, tests]
date: 2026-12-02
---

# 0069. Закрыть TOCTOU при записи в удалённого родителя и гонки отзыва токена при записи

## Проблема
Под уровнем изоляции `READ COMMITTED` выявлены два класса гонок при записи:
1. **TOCTOU против мягкого удаления родителя (`decisions/0005-soft-delete.md`):**
   - `POST /articles/{id}/comments` (`src/backend.py:377-379`, `src/db/comment.py:86-116`) и `PUT /articles/{id}/like|dislike`, `PUT /comments/{id}/like|dislike` (`src/db/article.py:410-482`, `src/db/comment.py:169-241`) не блокируют строки `Article`/`Comment` через `FOR SHARE` перед вставкой. Возможна запись комментария или реакции к уже мягко удалённой статье/комментарию (`201`/`204`).
2. **Гонка отзыва токенов и удаления аккаунта при операциях записи:**
   - `PATCH /users/me` (`src/api/routes/users_me.py:188`, `src/backend.py:131-146`) вызывает `require_auth(session)` без `lock_user=True`, затем берёт `FOR UPDATE` на строку пользователя в `lock_user_and_targets`, но не перепроверяет `access_token` после получения блокировки (пропускает `PATCH` после `logout-all`/`PUT /users/me/password`, а для удалённого аккаунта возвращает `404` или `204` при `{}` вместо `401`).
   - В `POST /articles` (`article.post`) и `POST /articles/{id}/comments` (`comment.add`) строка автора не блокируется `FOR SHARE`, что допускает создание статьи/комментария после `DELETE /users/me` или `logout-all`.

## Что нужно сделать
1. В `src/db/article.py` и `src/db/comment.py` блокировать родительские строки (`Article`, родительский `Comment`) через `FOR SHARE` перед записью дочерних сущностей, проверяя `is_deleted.is_(False)` под блокировкой.
2. Перепроверять `access_token` и `User.is_deleted.is_(False)` под блокировкой пользователя в `PATCH /users/me` и операциях создания контента (`POST /articles`, `POST /articles/{id}/comments`), сохраняя единый канонический порядок блокировок без дедлоков.
3. Покрыть детерминированными тестами гонок в `tests/routes/test_concurrency.py` и/или unit-тестах.

## Готово, когда
- Параллельная запись комментария/реакции к удаляемой статье/комментарию не создаёт «висячих» дочерних строк и корректно возвращает `404`.
- Операции записи после параллельного `logout-all`, смены пароля или `DELETE /users/me` возвращают `401` без модификации БД.
- `make verify` и полный `make test` проходят без ошибок.


## Итог: WontFix — осознанно принятый риск (`decisions/0019`, масштаб MVP контентной платформы; закрыто без ветки)
