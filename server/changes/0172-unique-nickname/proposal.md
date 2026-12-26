---
id: 0172
title: Сделать nickname уникальным аналогично username
areas: [api, db, users, tests]
date: 2026-12-26
priority: P1
spec_required: true
recommended_model: pro
---

# 0172. Сделать `nickname` уникальным аналогично `username`

## Цель

Гарантировать на уровне БД и API уникальность отображаемого имени `users.nickname` по тому же правилу сравнения, что и `username` (MySQL `utf8mb4_0900_ai_ci`: регистро- и диакритико-независимо), чтобы два пользователя не могли иметь одинаковый `nickname` ни при регистрации, ни при обновлении профиля (включая параллельные запросы).

## Контекст и проблема

Сейчас в схеме БД `server/src/db/scheme/user.py` ограничение уникальности стоит только на `users.username` (PK) и `users.email` (`unique=True`). Поле `users.nickname` не уникально:
- в `POST /users` (`REQ-USR-001`) два аккаунта могут зарегистрироваться с одинаковым `nickname`;
- в `PATCH /users/me` (`REQ-USR-003`) пользователь может сменить свой `nickname` на уже занятый другим пользователем;
- в `PATCH /users/me` и `server/openapi.json` не предусмотрен ответ `409 /errors/conflict`.

## Инварианты

- Уникальность `users.nickname` обеспечивается самой схемой MySQL (`UNIQUE` на колонке `nickname`, collation `utf8mb4_0900_ai_ci`), а не только проверками в Python (`ARCH_INVARIANTS.md`).
- Сравнение вариантов `nickname` (регистр/диакритика) выполняется на стороне MySQL (`utf8mb4_0900_ai_ci`), без расходящихся Python-проверок.
- Параллельные гонки (`POST /users` + `POST /users`, `PATCH /users/me` + `PATCH /users/me`, `POST /users` + `PATCH /users/me` с одним и тем же `nickname`) не дают `500`: побеждает ровно один запрос, проигравший получает `409 /errors/conflict` (перехват только MySQL `1062 ER_DUP_ENTRY`, без маскировки прочих `IntegrityError`).
- Атомарность мутаций (`ADR 0009`): при `409 Conflict` в `PATCH /users/me` ни одно другое переданное поле (`avatar`, `description`) и `user_name_history` не меняются.
- Повторная передача собственного текущего `nickname` в `PATCH /users/me` остаётся идемпотентной (`204 No Content`).

## Область изменений

- Целевые спецификации: `server/specs/users.md` (`REQ-USR-001`, `REQ-USR-003`, `REQ-USR-011`).
- Схема БД: `server/src/db/scheme/user.py` (`unique=True` на `nickname`).
- Логика БД и маршруты: `server/src/db/user.py` (`add_user`, `update_nickname`), `server/src/api/routes/users.py`, `server/src/api/routes/users_me.py`, `server/openapi.json`.
- Тесты: unit-тесты схемы и `src/db/tests/test_user.py`, e2e-тесты `tests/routes/test_users.py`, `tests/routes/test_users_me.py`, `tests/routes/test_atomicity.py` и конкурентный тест в `tests/routes/test_concurrency.py` (при необходимости — по согласованию существующих тестов через `ALLOW_TEST_CHANGES_PATHS`, если потребуются правки старых тестов).
- Релевантные ADR: `decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0009-api-atomicity.md`, `decisions/0019-accepted-risks-and-open-backlog.md`.

## Ограничения

- Миграций пока нет: локальную/тестовую БД после добавления `UNIQUE` потребуется пересоздать (`make init-db` / тестовые фикстуры).
- Для `client/`: добавляется новый возможный код `409 /errors/conflict` на `PATCH /users/me`; `POST /users` уже документирует `409`.
- Перед реализацией обязателен `grill` и утверждение дельты `spec.md` + `approved.sha256` (`spec_required: true`).

## Контракт API

- `POST /users`:
  - существующий ответ `409 /errors/conflict` расширяется на конфликт `nickname` (как при предварительной проверке, так и при гонке по `1062 ER_DUP_ENTRY`).
- `PATCH /users/me`:
  - в `RouteContract` и `server/openapi.json` добавляется `ErrorType.Conflict` (`409 /errors/conflict`).
  - передача собственного текущего `nickname` возвращает `204`.
  - передача `nickname`, занятого другим пользователем, возвращает `409 /errors/conflict` и откатывает всю транзакцию.

**Развилки для `grill` перед написанием `spec.md`:**
1. **`nickname` удалённых аккаунтов:** остаётся занятым навсегда (как `username` и `email` в `ADR 0005`) или освобождается при мягком удалении (через переименование/заглушку в БД)?
2. **Резервирование прежних имён из `user_name_history`:** освобождается ли старый `nickname` для других пользователей сразу после смены, или остаётся зарезервированным?
3. **Крайние пробельные/невидимые символы (`NO PAD` в MySQL):** нужно ли добавить `x-no-edge-whitespace` для `nickname` (как для тегов в `ADR 0007`), чтобы не было визуальных дубликатов `"Frog"` и `"Frog "`?
4. **Смена только регистра собственного `nickname` (`"Frog"` → `"frog"`):** возвращать `204` без записи в `user_name_history` (выравнивание с `utf8mb4_0900_ai_ci`) или сохранять текущее поведение из `REQ-USR-003`?
5. **Детализация текста `409` при гонке `1062 ER_DUP_ENTRY` в `POST /users`:** общий текст (`"Username, nickname, or email is already taken"`) vs разбор имени ключа.

## Критерии приёмки

- [ ] AC-01. На уровне схемы MySQL `users.nickname` имеет ограничение уникальности `UNIQUE` (коллизия по регистру и диакритике `utf8mb4_0900_ai_ci` отклоняется самой БД).
- [ ] AC-02. `POST /users` с уже занятым `nickname` (включая другой регистр/диакритику) возвращает `409 /errors/conflict` и не создаёт пользователя.
- [ ] AC-03. `PATCH /users/me` с `nickname`, занятым другим пользователем (включая другой регистр/диакритику), возвращает `409 /errors/conflict` и атомарно откатывает остальные поля запроса (`avatar`, `description`) и `user_name_history`; передача собственного текущего `nickname` возвращает `204`.
- [ ] AC-04. Параллельные `POST /users` и/или `PATCH /users/me` с одинаковым `nickname` не возвращают `500`: ровно один запрос успешен (`201`/`204`), остальные получают `409 /errors/conflict`.
- [ ] AC-05. Поведение для мягко удалённых аккаунтов, `user_name_history`, крайних пробелов и смены регистра закреплено в утверждённой дельте `spec.md` и подтверждено тестами.
- [ ] AC-06. Контракт `PATCH /users/me` и `POST /users` синхронизирован в `src/api/registry.py`, докстрингах маршрутов и `server/openapi.json` (`make openapi`).

## Проверочные сценарии

- AC-01. Прямая вставка в MySQL двух строк в `users` с `nickname` `"Frog"` и `"frog"` / `"ёж"` и `"еж"` → `IntegrityError` (`1062`).
- AC-02. `POST /users` с `nickname` существующего пользователя в другом регистре → `409 /errors/conflict`, число строк в `users` не изменилось.
- AC-03. `PATCH /users/me` с `{"nickname": "<чужой>", "description": "changed", "avatar": "https://cdn.example.com/a.png"}` → `409 /errors/conflict`, `description`, `avatar`, `nickname` и `user_name_history` не изменились; повторный `PATCH /users/me` со своим `nickname` → `204`.
- AC-04. Конкурентный запуск нескольких `POST /users` и `PATCH /users/me` (а также `POST /users` vs `PATCH /users/me`) с одним `nickname` → ровно один победитель (`201`/`204`), остальные `409`, в БД ровно одна строка с этим `nickname`.
- AC-05. Проверки по решениям, утверждённым в `spec.md` после `grill`.
- AC-06. `make openapi` + `src/api/tests/test_openapi.py` подтверждают наличие `409` на `PATCH /users/me` и `POST /users`.

## Перед закрытием

1. Выполнить `make openapi`, форматирование `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review`).
3. Перенести изменения поведения в `server/specs/users.md` (и при необходимости в `decisions/`).
4. Удалить папку `server/changes/0172-unique-nickname/` и строку из `server/changes/ROADMAP.md`; вывести в финальном отчёте в чате таблицу доказательств AC и проверенные аналоги и предложить короткое однострочное сообщение коммита `#172 <короткая фраза>`.
