---
id: 0122
title: Сериализовать PATCH /users/me с отзывом доступа и сменой никнейма
areas: [auth, api, db, tests]
date: 2026-12-15
priority: P0
audit: "0120"
findings: [AUD-002, AUD-003]
---

# 0122. Сериализовать PATCH /users/me с отзывом доступа и сменой никнейма

## Цель

Защитить изменение профиля от пересечения с отзывом токена и от потери подтверждённых имён.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P0 · AUD-002, AUD-003.

`src/api/routes/users_me.py:173` пропускает блокировку и повторную проверку из `src/api/shared.py:219–231`. В опыте с уже начатым отзывом PATCH записал описание и вернул 204, повтор дал 401. В `src/db/user.py:469–481` два обновления прочитали Alpha. После Bravo и Charlie в истории осталась только Alpha. Контентное исключение ADR 0019 не охватывает безопасность аккаунта.

## Инварианты

Если отзыв первым заблокировал аккаунт и завершился успешно, параллельный PATCH не меняет профиль. Каждое заменённое подтверждённое имя сохраняется в истории в соответствии с её уникальным ключом.

## Первопричина

Между проверкой авторизации и изменением профиля нет общей блокировки аккаунта. Два запроса могут прочитать одно старое имя до записи истории.

## Область изменений

`api_users_me_patch`, `require_auth`, `rows.lock_user`, `backend.update_user_info`, `user.update_nickname`, запись `user_name_history` и все операции отзыва. Сопоставить с изменением пароля и email, ADR 0009, 0012 и 0019.

## Ограничения

Сохранить READ COMMITTED, атомарность нескольких полей и порядок блокировок Auth. Не переносить это требование на обычные записи контента.

## Контракт API

`PATCH /users/me` сохраняет 204 при успехе и 401 с Problem Details для недействительного токена. Новых полей и публичных методов нет.

## Критерии приёмки

- [x] AC-01 (AUD-002). Если отзыв завершился первым, PATCH возвращает 401 без изменений профиля и истории. Если PATCH завершился первым, последующий отзыв остаётся в силе. Обе последовательности завершаются без 500.
- [x] AC-02 (AUD-003). Две успешные смены разных имён оставляют в истории исходное и промежуточное имена. Повтор текущего имени не создаёт лишней записи.

## Проверочные сценарии

- AC-01. Для logout, logout-all, смены пароля и удаления аккаунта воспроизвести оба порядка с PATCH на MySQL. Подтвердить реальное ожидание, проверить HTTP-ответы, повторный запрос и строки БД после завершения.
- AC-02. Остановить первую смену имени перед фиксацией, начать вторую, затем завершить обе. Для Alpha → Bravo → Charlie проверить Charlie в профиле и Alpha, Bravo в истории. Повторить в обратном порядке и повторно отправить текущее имя.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0122-serialize-profile-patch`.
- **Что сделано** — в `src/api/routes/users_me.py::api_users_me_patch` включена блокировка строки пользователя и повторная проверка токена `require_auth(session, lock_user=True)` с явным `session.rollback()` при ошибке авторизации; обновлена документация `src/db/rows.py::lock_user`; добавлены детерминированные e2e-тесты конкурентности на MySQL в `tests/routes/test_concurrency.py` (`test_revocation_blocks_profile_patch`, `test_profile_patch_before_revocation`, `test_profile_patch_concurrent_nickname_history`).
- **Причины и решения** — `api_users_me_patch` вызывал `require_auth(session)` без `lock_user=True`, из-за чего изменение профиля не сериализовалось по `users.username FOR UPDATE` с операциями отзыва сессий (AUD-002) и параллельными сменами `nickname` в `user.update_nickname` (AUD-003). Перевод `PATCH /users/me` на общий механизм `require_auth(session, lock_user=True)` при `READ COMMITTED` сохраняет единый порядок блокировок контура Auth (`users` PK `FOR UPDATE` до чтения/записи дочерних таблиц), не меняет контракт API и не затрагивает контентные маршруты (ADR 0009, 0012, 0019).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-002) | `tests/routes/test_concurrency.py::test_revocation_blocks_profile_patch` и `test_profile_patch_before_revocation` (оба порядка с `logout`, `logout_all`, `change_password`, `delete_user` на MySQL, ожидание `%FOR UPDATE%` в `processlist`, проверка 401/204, повторного `GET /users/me` и всех таблиц БД через `read_all_rows()`) — 8 passed | PASS |
| AC-02 (AUD-003) | `tests/routes/test_concurrency.py::test_profile_patch_concurrent_nickname_history` (`Alpha → Bravo → Charlie` и `Alpha → Charlie → Bravo` с ожиданием `%FOR UPDATE%`, проверка `users.nickname`, `user_name_history` и повторной отправки текущего имени без лишней записи) — 2 passed | PASS |

**Проверенные аналогичные места** — `PUT /users/me/password` (`src/api/routes/users_me_password.py:69`), `PUT /users/me/email` (`src/api/routes/users_me_email.py:71`), `DELETE /users/me` (`src/api/routes/users_me.py:231`), `POST /auth/logout` (`src/api/routes/auth_logout.py:78`), `POST /auth/logout-all` (`src/api/routes/auth_logout_all.py:56`) уже используют `require_auth(session, lock_user=True)` и `session.rollback()`; `POST /auth/refresh` и `POST /auth/login` соблюдают тот же порядок блокировки `users`; `GET /users/me` только читает данные; контентные маршруты оставлены без `lock_user=True` согласно ADR 0019 §1.1.
