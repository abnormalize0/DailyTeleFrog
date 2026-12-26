---
id: 0172
title: Сделать nickname уникальным с вечным закреплением и ограничением частоты смены
areas: [api, db, users, tests]
date: 2026-12-26
priority: P1
spec_required: true
recommended_model: pro
---

# 0172. Сделать `nickname` уникальным с вечным закреплением и ограничением частоты смены

## Цель

Защитить отображаемое имя (`nickname`) пользователя от захвата и имперсонации на уровне БД и API:

- каждый `nickname` (текущий и любой ранее использованный пользователем, включая мягко удалённые аккаунты) навсегда закреплён за своим владельцем по правилам сравнения MySQL `utf8mb4_0900_ai_ci` (регистро- и диакритико-независимо);
- пользователь может вернуться к своему прошлому `nickname`, но другой пользователь не может занять ни текущий, ни прошлый чужой `nickname`;
- чтобы один пользователь не мог массово скупать свободные имена, смена `nickname` на другой ограничена частотой **не чаще 1 раза в 7 дней** (первая смена после регистрации доступна сразу; правка регистра/диакритики текущего ника и повтор своего текущего ника не ограничены), а `GET /users/me` заранее отдаёт клиенту дату доступности следующей смены (`nickname_change_available_at`);
- запрещены крайние пробельные и невидимые символы в `nickname`, чтобы исключить визуальных двойников;
- при параллельной гонке регистрации или смены ника сервер возвращает `409 /errors/conflict` с указанием конкретного конфликтующего поля вместо `500`.

## Контекст и проблема

Сейчас в схеме БД `server/src/db/scheme/user.py` ограничение уникальности стоит только на `users.username` (PK) и `users.email` (`unique=True`). Поле `users.nickname` не уникально и не имеет ограничения частоты смены:

- в `POST /users` (`REQ-USR-001`) два аккаунта могут зарегистрироваться с одинаковым `nickname`, либо новый аккаунт может занять прошлый `nickname` существующего пользователя;
- в `PATCH /users/me` (`REQ-USR-003`) пользователь может занять чужой текущий или прошлый `nickname`, а также менять ник сколь угодно часто;
- `nickname` допускает крайние пробельные/невидимые символы, что при `NO PAD` в MySQL `utf8mb4_0900_ai_ci` позволяет создавать визуальных двойников (`"Frog"` и `"Frog "`);
- в `PATCH /users/me` и `server/openapi.json` не предусмотрены ответы `409 /errors/conflict` и `429 /errors/too-many-requests`, а в `GET /users/me` нет поля, позволяющего клиенту заранее показать пользователю, когда снова можно сменить `nickname`;
- при параллельной гонке в `POST /users` сервер возвращает общий текст `"Username or email is already taken"` вместо указания конкретного поля (`username`, `email` или `nickname`).

## Инварианты

- **Уникальность и вечное закрепление в MySQL:** уникальность текущих `nickname` (`users.nickname`) и вечное закрепление всех занятых и прошлых `nickname` обеспечиваются самой схемой MySQL (`UNIQUE` / `PRIMARY KEY` с collation `utf8mb4_0900_ai_ci`), а не только проверками в Python (`ARCH_INVARIANTS.md`).
- **Сравнение строк в MySQL:** определение эквивалентности вариантов `nickname` (регистр и диакритика, например `"Frog"`/`"frog"`, `"Еж"`/`"Ёж"`) выполняется на стороне MySQL (`utf8mb4_0900_ai_ci`), без расходящихся Python-проверок.
- **Мягко удалённые аккаунты (`ADR 0005`):** при мягком удалении аккаунта (`DELETE /users/me`) и его текущий `nickname`, и все ранее использованные им `nickname` остаются навсегда закреплёнными за этим аккаунтом (недоступны другим пользователям и сохраняются для будущего восстановления аккаунта в задаче `0176`).
- **Ограничение частоты смены (`7` дней):**
  - первая смена `nickname` после регистрации доступна сразу;
  - смена `nickname` на другой (включая возврат к своему прежнему `nickname`, отличающемуся от текущего по `utf8mb4_0900_ai_ci`) разрешена не чаще 1 раза в 7 дней и при успехе устанавливает окно ограничения на следующие 7 дней;
  - правка только регистра или диакритики собственного текущего `nickname` (эквивалентного текущему по `utf8mb4_0900_ai_ci`, например `"frog"` → `"Frog"`, `"Еж"` → `"Ёж"`) и повторная передача точно такого же `nickname` не блокируются таймером и не запускают/не продлевают его;
  - изменение только `avatar`/`description` (без смены `nickname`) не блокируется таймером смены ника;
  - при активном ограничении попытка сменить `nickname` на другой (в т.ч. уже занятый другим пользователем) возвращает `429 /errors/too-many-requests` с заголовком `Retry-After` (приоритет `429` выше `409`).
- **Отсутствие визуальных двойников (`ADR 0007`):** `nickname` в `POST /users` и `PATCH /users/me` отклоняет ведущие и хвостовые пробельные и невидимые символы (`x-no-edge-whitespace: true`, `422 /errors/validation`), сохраняя поддержку внутренних пробелов.
- **Конкурентность и точное поле при гонке:** параллельные гонки (`POST /users` + `POST /users`, `PATCH /users/me` + `PATCH /users/me`, `POST /users` + `PATCH /users/me`) не дают `500` и дедлоков `1213`: побеждает ровно один запрос, проигравший получает `409 /errors/conflict` с указанием конкретного конфликтующего поля (перехват только MySQL `1062 ER_DUP_ENTRY`, без маскировки прочих `IntegrityError`). Параллельные `PATCH /users/me` одного пользователя сериализуются через `FOR UPDATE`: первый меняет ник и запускает 7-дневный таймер, второй получает `429 /errors/too-many-requests`.
- **Атомарность мутаций (`ADR 0009`):** при `409 Conflict` или `429 Too Many Requests` в `PATCH /users/me` ни одно другое переданное поле (`avatar`, `description`), ни `user_name_history`, ни таблица закреплённых ников, ни таймер смены ника не меняются; при `409 Conflict` в `POST /users` не создаётся ни строка пользователя, ни запись закреплённого ника.

## Область изменений

- Целевые спецификации: `server/specs/users.md` (`REQ-USR-001`, `REQ-USR-002`, `REQ-USR-003`, `REQ-USR-006`, `REQ-USR-011`, новое требование `REQ-USR-012`), `server/specs/system.md` (`REQ-SYS-003`, `REQ-SYS-009`).
- Схема БД: `server/src/db/scheme/user.py` (явный `UNIQUE` на `email` и `nickname`, колонка `nickname_change_available_at`), новая таблица закреплённых ников `server/src/db/scheme/user_nickname.py`, `server/src/db/scheme/__init__.py`.
- Конфигурация и ошибки: `server/src/config.py`, `server/src/request_status.py` (`ErrorType.TooManyRequests`, `retry_after`), `server/src/api/errors.py`, `server/src/api/openapi.py`.
- Логика БД, бэкенд, схемы и маршруты: `server/src/db/rows.py`, `server/src/db/user.py`, `server/src/backend.py`, `server/src/api/schemas/users.py`, `server/src/api/routes/users.py`, `server/src/api/routes/users_me.py`, `server/openapi.json`.
- Обновление правил `grill` (согласовано пользователем в рамках задачи): `server/.agents/skills/plan-change/SKILL.md` (защищённый путь — `ALLOW_PROTECTED_PATHS`).
- Тесты: unit-тесты схемы, `src/db/tests/test_user.py`, `src/db/tests/test_rows.py`, `src/tests/test_request_status.py`, `src/api/tests/test_api_errors.py`, `src/api/tests/test_shared.py`, `src/api/tests/test_openapi.py`, `tests/test_helpers_contract.py`, `tests/helpers.py`, e2e-тесты `tests/routes/test_users.py`, `tests/routes/test_users_me.py`, `tests/routes/test_atomicity.py`, `tests/routes/test_concurrency.py` (с согласованным обновлением 7 существующих тестовых файлов, затрагиваемых сменой контракта — см. `design.md` §6, через `ALLOW_TEST_CHANGES_PATHS`).
- Релевантные ADR: `decisions/0034-nickname-uniqueness-and-cooldown.md` (продуктовые правила и пользовательские сценарии), `decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0009-api-atomicity.md`, `decisions/0019-accepted-risks-and-open-backlog.md`.

## Ограничения

- Миграций пока нет: локальную/тестовую БД после изменения схемы потребуется пересоздать (`make init-db` / тестовые фикстуры).
- Для `client/` (`breaking`):
  - на `POST /users` и `PATCH /users/me` добавляется валидация `x-no-edge-whitespace: true` для `nickname` (`422` при крайних пробелах/невидимых символах);
  - на `PATCH /users/me` добавляются коды `409 /errors/conflict` и `429 /errors/too-many-requests` (с заголовком `Retry-After`);
  - в `GET /users/me` добавляется новое опциональное поле `nickname_change_available_at` (`int | null`, мс с 1970 года);
  - `POST /users` расширяет `409 /errors/conflict` на занятый (текущий или прошлый) `nickname` и возвращает конкретное конфликтующее поле даже при гонке.
- Перед реализацией обязателен `Spec Reviewer` + утверждение дельты `spec.md` и фиксация `approved.sha256` пользователем (`spec_required: true`).

## Контракт API

- `POST /users`:
  - `nickname` валидируется дополнительно по `x-no-edge-whitespace: true` (`422` с `"must not have leading or trailing whitespace"`).
  - `409 /errors/conflict` возвращается при занятости `username`, `email` или `nickname` (как текущего, так и прошлого чужого, включая мягко удалённые аккаунты) в порядке `username` → `email` → `nickname` с точным текстом:
    - `"User with username <username> already exists"`,
    - `"User with email <email> already exists"`,
    - `"User with nickname <nickname> already exists"`.
  - При одновременной гонке `1062 ER_DUP_ENTRY` сервер также определяет конфликтующее поле по явному имени сработавшего уникального ключа БД и возвращает соответствующий точный текст; запасной общий текст не используется — нераспознанный ключ `1062` пробрасывается как необработанная ошибка (`500`), чтобы расхождение схемы/СУБД сразу ловилось тестами и логами.
- `GET /users/me`:
  - в список допустимых значений `requested_data` добавляется `nickname_change_available_at` (итого 12 полей).
  - значение поля — timestamp в мс с 1970 года (`int`), когда следующая смена `nickname` станет доступна, либо `null`, если менять `nickname` можно прямо сейчас (ранее не менялся или 7-дневный срок уже истёк).
- `PATCH /users/me`:
  - `nickname` валидируется дополнительно по `x-no-edge-whitespace: true` (`422`).
  - в `RouteContract` и `server/openapi.json` добавляются `ErrorType.Conflict` (`409 /errors/conflict`) и `ErrorType.TooManyRequests` (`429 /errors/too-many-requests` с заголовком `Retry-After`).
  - передача точно такого же текущего `nickname` → `204` (без записи в `name_history`, без проверки и обновления таймера).
  - смена только регистра/диакритики текущего `nickname` (равного текущему по `utf8mb4_0900_ai_ci`) → `204` (обновляется написание, прежнее пишется в `name_history`, без проверки и обновления таймера).
  - смена на другой `nickname` (новый или собственный прошлый из `name_history`):
    - если 7-дневное ограничение активно → `429 /errors/too-many-requests`, заголовок `Retry-After: <целые секунды >= 1>`, `detail: "Nickname can only be changed once every 7 days"`, транзакция откатывается (проверяется до `409`);
    - если `nickname` занят другим пользователем (как текущий, так и прошлый, включая удалённый аккаунт, и включая гонку `1062`) → `409 /errors/conflict`, `detail: "User with nickname <nickname> already exists"`, транзакция откатывается;
    - иначе → `204`, `nickname` обновляется, новый ник закрепляется за пользователем, прежний добавляется в `name_history`, устанавливается `nickname_change_available_at = now + 7 дней`.

## Критерии приёмки

- [ ] AC-01. На уровне схемы MySQL `users.nickname` имеет ограничение уникальности `UNIQUE`, а все текущие и прошлые `nickname` закреплены за владельцем в таблице закреплённых ников с `PRIMARY KEY` (коллизии по регистру и диакритике `utf8mb4_0900_ai_ci` отклоняются самой БД).
- [ ] AC-02. `POST /users` с `nickname`, занятым другим пользователем (текущим, прошлым из истории или мягко удалённым аккаунтом, в т.ч. в другом регистре/диакритике), возвращает `409 /errors/conflict` (`"User with nickname <nickname> already exists"`) и не создаёт ни пользователя, ни запись закрепления.
- [ ] AC-03. `PATCH /users/me` с `nickname`, занятым другим пользователем (текущим, прошлым или удалённым, в т.ч. в другом регистре/диакритике), возвращает `409 /errors/conflict` (`"User with nickname <nickname> already exists"`) и атомарно откатывает остальные поля запроса (`avatar`, `description`), `user_name_history`, закреплённые ники и таймер.
- [ ] AC-04. Ограничение частоты смены `nickname` (7 дней): первая смена после регистрации доступна сразу; повторная смена на другой ник (включая возврат к своему прежнему нику) в течение 7 дней отклоняется с `429 /errors/too-many-requests`, заголовком `Retry-After >= 1` и атомарным откатом всех полей запроса (приоритет `429` выше `409`); после истечения 7 дней разрешена смена на свободный или свой прежний ник; повтор текущего ника, смена только регистра/диакритики текущего ника (`"Frog"` → `"frog"`, `"Еж"` → `"Ёж"`) и обновление только `avatar`/`description` во время ограничения проходят с `204` и не изменяют таймер.
- [ ] AC-05. `GET /users/me?requested_data=nickname_change_available_at` возвращает `null` до первой смены ника и после истечения 7 дней, а в период действия ограничения — положительный Unix-timestamp в мс (`> now`), соответствующий моменту снятия ограничения.
- [ ] AC-06. Валидация `nickname` в `POST /users` и `PATCH /users/me` отклоняет ведущие и хвостовые пробельные и невидимые символы (`" Frog"`, `"Frog "`, `"Frog\u200b"`) с `422 /errors/validation` (`pointer: "/nickname"`, `detail: "must not have leading or trailing whitespace"`), сохраняя допустимость внутренних пробелов (`"Жаба 🐸"`, `"two words"`).
- [ ] AC-07. Параллельные гонки (`POST /users` + `POST /users`, `PATCH /users/me` + `PATCH /users/me` разных пользователей, `POST /users` + `PATCH /users/me` с одним и тем же `nickname`, а также `POST /users` с чужим прошлым ником в момент его освобождения) не дают `500` и дедлоков: побеждает ровно один запрос (`201`/`204`), проигравшие получают `409 /errors/conflict` с указанием конкретного конфликтующего поля (`username`/`email`/`nickname`); параллельные `PATCH /users/me` одного пользователя с разными новыми никами сериализуются (`204` + `429`).
- [ ] AC-08. Контракт `POST /users`, `GET /users/me` и `PATCH /users/me` (включая `x-no-edge-whitespace`, `nickname_change_available_at`, `409`, `429` с заголовком `Retry-After`) синхронизирован в `src/api/schemas/`, `register_contract` маршрутов (`src/api/routes/users_me.py`), `src/api/errors.py`, `src/api/openapi.py`, докстрингах маршрутов и `server/openapi.json` (`make openapi`).

## Проверочные сценарии

- AC-01. Прямая вставка в MySQL двух строк в `users` с `nickname` `"Frog"` и `"frog"` / `"ёж"` и `"еж"`, а также повторная вставка чужого закреплённого ника в таблицу закреплённых ников → `IntegrityError` (`1062`).
- AC-02. `POST /users` с текущим ником активного пользователя, прошлым ником (после смены) и текущим/прошлым ником мягко удалённого пользователя (в т.ч. в другом регистре/диакритике) → `409 /errors/conflict` (`"User with nickname <...> already exists"`), число строк в `users` и таблице закреплённых ников не изменилось; атомарность последней записи (`fail_write("INSERT", "user_nicknames")` в `tests/routes/test_atomicity.py`) откатывает вставку в `users` (`0` новых строк).
- AC-03. `PATCH /users/me` с `{"nickname": "<чужой текущий/прошлый/удалённый>", "description": "changed", "avatar": "https://cdn.example.com/a.png"}` → `409 /errors/conflict`, ни одна таблица в БД не изменилась; атомарность последней записи (`fail_write("INSERT", "user_nicknames")` в `tests/routes/test_atomicity.py`) откатывает `users` и `user_name_history` (`read_all_rows() == before`).
- AC-04.
  - Новый пользователь сразу меняет ник `"Alpha"` → `"Beta"` → `204`.
  - Сразу пытается сменить на `"Gamma"`, на свой прежний `"Alpha"` и на чужой занятый ник `"Other"` → во всех трёх случаях `429 /errors/too-many-requests` с `Retry-After >= 1` и атомарным откатом `avatar`/`description`.
  - В тот же период отправляет `PATCH /users/me` с `{"nickname": "Beta"}`, `{"nickname": "beta"}` / `{"nickname": "Ёж"}` (если текущий `"Еж"`) и `{"avatar": "...", "description": "..."}` → `204`, `nickname_change_available_at` не меняется.
  - После истечения 7 дней успешно возвращается на свой прежний `"Alpha"` → `204`, запускается новый 7-дневный таймер.
- AC-05. `GET /users/me?requested_data=nickname_change_available_at` до смены → `{"nickname_change_available_at": null}`; сразу после смены → `int` в пределах `[now + 7d - delta, now + 7d]`; после истечения 7 дней → `{"nickname_change_available_at": null}`.
- AC-06. `POST /users` и `PATCH /users/me` с `" Frog"`, `"Frog "`, `"Frog\u200b"`, `"\u3164Frog"` → `422` (`pointer: "/nickname"`, `detail: "must not have leading or trailing whitespace"`); `"Жаба 🐸"` и `"two words"` → `201`/`204`.
- AC-07.
  - Конкурентные `POST /users` (одинаковый `nickname`), `PATCH /users/me` (разные пользователи, одинаковый `nickname`) и упорядоченная гонка `POST /users` ↔ `PATCH /users/me` → ровно один победитель (`201`/`204`), остальные `409` с точным `"User with nickname <...> already exists"`, в БД ровно один владелец ника; упорядоченные гонки по `username` и `email` в `POST /users` возвращают точные сообщения для `username`/`email`.
  - Упорядоченная гонка двух `PATCH /users/me` одного пользователя с разными новыми никами → первый `204`, второй `429`.
- AC-08. `make openapi` + `src/api/tests/test_openapi.py` подтверждают `x-no-edge-whitespace` на `nickname`, поле `nickname_change_available_at` (`int | null`) в `GET /users/me`, `409` на `POST /users` и `PATCH /users/me`, `429` с заголовком `Retry-After` на `PATCH /users/me`.

## Перед закрытием

1. Выполнить `make openapi`, форматирование `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review`).
3. Перенести изменения поведения в `server/specs/users.md`, `server/specs/system.md` и обновить `decisions/0034-nickname-uniqueness-and-cooldown.md` (`implementation` / чеклист) и затронутые ADR (`decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0009-api-atomicity.md`).
4. Удалить папку `server/changes/0172-unique-nickname/` и строку из `server/changes/ROADMAP.md`; вывести в финальном отчёте в чате таблицу доказательств AC и проверенные аналоги и предложить короткое однострочное сообщение коммита `#172 <короткая фраза>`.
