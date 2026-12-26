# Spec: 0172. Уникальность `nickname`, вечное закрепление и ограничение частоты смены

- **Целевая спецификация:** `server/specs/users.md`, `server/specs/system.md`
- **Связанные ADR:** `decisions/0034-nickname-uniqueness-and-cooldown.md` (продуктовые правила и пользовательские сценарии), `decisions/0004-rest-api.md`, `decisions/0005-soft-delete.md`, `decisions/0007-input-rules.md`, `decisions/0009-api-atomicity.md`, `decisions/0019-accepted-risks-and-open-backlog.md`
- **Статус утверждения:** `draft` *(после утверждения **только пользователь** фиксирует `approved.sha256` командой `make approve-spec CHANGE=0172-unique-nickname` по `proposal.md`, `spec.md` и `design.md` и коммитит его)*

## ADDED

### REQ-USR-012. Серверный контракт вечного закрепления `nickname` и 7-дневного ограничения смены

- **Связь с AC:** `AC-01`, `AC-03`, `AC-04`, `AC-05`, `AC-07`
- **Продуктовые правила и UX-сценарии:** [decisions/0034-nickname-uniqueness-and-cooldown.md](../../decisions/0034-nickname-uniqueness-and-cooldown.md)
- **GIVEN** текущие и все ранее использованные `nickname` закреплены за владельцем на уровне ограничений БД с collation MySQL `utf8mb4_0900_ai_ci` (регистро- и диакритико-независимое сравнение, правило `NO PAD`)
- **AND** интервал между сменами `nickname` на другой составляет `7` дней (`604 800 000` мс); до первой смены после регистрации ограничение не активно

**Scenario Outline:** серверные ответы и побочные эффекты `PATCH /users/me`
- **GIVEN** авторизованный пользователь `alice` имеет текущий `nickname` `"Еж"` и собственный прошлый `nickname` `"OldFrog"`; пользователь `bob` (активный или мягко удалённый) владеет текущим `nickname` `"BobNick"` и прошлым `nickname` `"BobOld"`
- **WHEN** `alice` отправляет `PATCH /users/me` с телом `<payload>` при состоянии таймера `<cooldown>`
- **THEN** сервер возвращает HTTP `<status>`, `type: "<error_type>"`, `detail: "<detail>"` и заголовок `Retry-After`: `<retry_after>`
- **AND** итоговый `users.nickname` равен `<result_nickname>`, прочие поля из `<payload>` сохранены = `<other_saved>`, состояние таймера = `<timer_after>`

**Examples:**

| cooldown | payload | status | error_type | detail | retry_after | result_nickname | other_saved | timer_after |
|---|---|---|---|---|---|---|---|---|
| не активно | `{"nickname": "NewNick", "description": "ok"}` | 204 | — | — | нет | `"NewNick"` | да | `now + 7d` |
| не активно (`>= 7d` прошло) | `{"nickname": "OldFrog"}` или `{"nickname": "oldfrog"}` | 204 | — | — | нет | переданное написание | — | `now + 7d` |
| не активно | `{"nickname": "Еж", "description": "ok"}` | 204 | — | — | нет | `"Еж"` | да | не активно |
| не активно | `{"nickname": "Ёж", "description": "ok"}` | 204 | — | — | нет | `"Ёж"` | да | не активно |
| не активно | `{"nickname": "BobNick", "description": "x"}` (или `"bobnick"`) | 409 | `/errors/conflict` | `"User with nickname <переданное написание> already exists"` | нет | `"Еж"` | нет (откат) | не активно |
| не активно | `{"nickname": "BobOld", "avatar": "https://cdn.example.com/a.png"}` (или `"bobold"`) | 409 | `/errors/conflict` | `"User with nickname <переданное написание> already exists"` | нет | `"Еж"` | нет (откат) | не активно |
| активно (`< 7d`) | `{"nickname": "AnotherNick", "description": "x"}` | 429 | `/errors/too-many-requests` | `"Nickname can only be changed once every 7 days"` | целое `>= 1` | `"Еж"` | нет (откат) | прежний |
| активно (`< 7d`) | `{"nickname": "OldFrog"}` | 429 | `/errors/too-many-requests` | `"Nickname can only be changed once every 7 days"` | целое `>= 1` | `"Еж"` | — | прежний |
| активно (`< 7d`) | `{"nickname": "BobNick"}` (приоритет `429 > 409`) | 429 | `/errors/too-many-requests` | `"Nickname can only be changed once every 7 days"` | целое `>= 1` | `"Еж"` | — | прежний |
| активно (`< 7d`) | `{"nickname": "Еж", "description": "ok"}` | 204 | — | — | нет | `"Еж"` | да | прежний |
| активно (`< 7d`) | `{"nickname": "Ёж", "description": "ok"}` | 204 | — | — | нет | `"Ёж"` | да | прежний |
| активно (`< 7d`) | `{"description": "ok"}` | 204 | — | — | нет | `"Еж"` | да | прежний |

- **GIVEN** параллельные запросы (`POST /users` + `POST /users`, `PATCH /users/me` + `PATCH /users/me` разных пользователей, `POST /users` + `PATCH /users/me`) претендуют на один свободный `nickname` либо `POST /users` претендует на `nickname`, который владелец одновременно меняет на новый
- **WHEN** транзакции выполняются конкурентно под `READ COMMITTED`
- **THEN** дедлоки `1213` и ответы `500` отсутствуют: для свободного `nickname` побеждает ровно один запрос (`201`/`204`), остальные получают `409 /errors/conflict` с `detail: "User with nickname <nickname> already exists"` и полным откатом транзакции; чужой прошлый `nickname` остаётся недоступен (`409`) даже в момент его смены владельцем
- **AND** в БД за каждым `nickname` (по `utf8mb4_0900_ai_ci`) закреплён ровно один владелец

## MODIFIED

### REQ-USR-001. Регистрация пользователя (`POST /users`)

- **Связь с AC:** `AC-01`, `AC-02`, `AC-06`, `AC-07`, `AC-08`
- **Что меняется:** добавляются `x-no-edge-whitespace: true` для `nickname`, уникальность и вечное закрепление `nickname` ([0034](../../decisions/0034-nickname-uniqueness-and-cooldown.md)), порядок проверок `username` → `email` → `nickname` и возврат точного поля при гонке без запасного общего текста (нераспознанный ключ `1062` → `500`).
- **GIVEN** клиент отправляет `POST /users` с валидным JSON-телом (`username`, `email`, `password`, `avatar`, `description` — по прежним правилам; `nickname`: 1–32 видимых символа, `x-not-blank`, без управляющих, `x-no-edge-whitespace: true`)
- **WHEN** `username`, `email` и `nickname` свободны среди всех аккаунтов (включая мягко удалённые) и всех закреплённых прошлых `nickname` (сравнение по `utf8mb4_0900_ai_ci`)
- **THEN** сервер атомарно создаёт аккаунт (`creation_date` в мс, `is_deleted = false`, пустая `name_history`, `nickname_change_available_at = null`) и закрепляет стартовый `nickname` за аккаунтом
- **AND** возвращает `201 Created` с `{"username": "<username>"}` без `Location` и токенов; при сбое последней записи транзакция откатывается (`0` новых строк, `REQ-SYS-008`)

- **GIVEN** `nickname` содержит ведущий или хвостовой пробельный либо невидимый символ (`" Frog"`, `"Frog "`, `"Frog\u200b"`, `"\u3164Frog"`)
- **WHEN** выполняется `POST /users`
- **THEN** сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/nickname", "detail": "must not have leading or trailing whitespace"}]`

- **GIVEN** `username`, `email` или `nickname` уже занят (текущим, прошлым чужим или удалённым аккаунтом, в т.ч. в другом регистре/диакритике)
- **WHEN** выполняется `POST /users` (включая параллельную гонку на уровне `1062 ER_DUP_ENTRY`)
- **THEN** сервер откатывает транзакцию и возвращает `409 /errors/conflict` с `detail` для первого/сработавшего поля в порядке `username` → `email` → `nickname`:
  - `"User with username <username> already exists"`,
  - `"User with email <email> already exists"`,
  - `"User with nickname <nickname> already exists"`
- **AND** при нераспознанном ключе `1062` ошибка не маскируется запасным общим текстом `409` и приводит к `500 /errors/internal-error`

### REQ-USR-002. Выборочное чтение собственного профиля (`GET /users/me`)

- **Связь с AC:** `AC-05`, `AC-08`
- **Что меняется:** в `requested_data` добавляется 12-е поле `nickname_change_available_at` (`int | null`, [0034](../../decisions/0034-nickname-uniqueness-and-cooldown.md)).
- **GIVEN** авторизованный пользователь вызывает `GET /users/me?requested_data=...` (до `12` допустимых значений, включая `nickname_change_available_at`)
- **WHEN** запрос валиден
- **THEN** в ответе `200 OK` возвращаются ровно запрошенные поля; `avatar`, `description` и `nickname_change_available_at` сохраняют явный `null`
- **AND** `nickname_change_available_at` равен Unix-timestamp в миллисекундах (`int > now`), если действует 7-дневное ограничение смены `nickname`, либо `null`, если `nickname` ещё не менялся или срок ограничения истёк (`<= now`)

### REQ-USR-003. Частичное обновление профиля и история имён (`PATCH /users/me`)

- **Связь с AC:** `AC-01`, `AC-03`, `AC-04`, `AC-06`, `AC-07`, `AC-08`
- **Что меняется:** добавляются `x-no-edge-whitespace: true` для `nickname`, правила `REQ-USR-012` (`409`, `429` с `Retry-After`, закрепление, 7-дневный таймер) и сериализация параллельных смен ника одного пользователя с учётом таймера.
- **GIVEN** авторизованный пользователь отправляет `PATCH /users/me` с подмножеством полей `nickname`, `avatar`, `description` (валидация `nickname` идентична `REQ-USR-001`, включая `x-no-edge-whitespace: true`)
- **WHEN** получена блокировка `FOR UPDATE` на записи пользователя (`REQ-AUTH-008`)
- **THEN**:
  - применяются правила и приоритет ошибок `REQ-USR-012` (`429` с `Retry-After` проверяется до `409`);
  - при ошибке `429`, `409` или сбое последней записи в БД вся транзакция откатывается атомарно (`REQ-SYS-008`);
  - при успехе (`204 No Content`) обновляются только переданные поля; при изменении написания `nickname` прежнее написание добавляется в `name_history` (уникальность пары `(username, old_name)` по `utf8mb4_0900_ai_ci`; точное повторение `nickname` запись в историю не добавляет); при переходе на другой `nickname` новое имя закрепляется за пользователем и устанавливается `nickname_change_available_at = now + 7d`;
  - два параллельных `PATCH /users/me` одного пользователя с разными новыми `nickname` сериализуются через `FOR UPDATE`: первый завершается `204` и выставляет 7-дневный таймер, второй видит активный таймер и завершается `429 /errors/too-many-requests`; запись после отзыва токена по-прежнему отклоняется с `401`.

### REQ-USR-006. Мягкое удаление аккаунта (`DELETE /users/me`)

- **Связь с AC:** `AC-01`, `AC-02`, `AC-03`
- **Что меняется:** текущий и все прошлые `nickname` мягко удалённого аккаунта остаются закреплёнными за ним навсегда ([0034](../../decisions/0034-nickname-uniqueness-and-cooldown.md)).
- **GIVEN** пользователь мягко удалил аккаунт через `DELETE /users/me` (`is_deleted = true`)
- **WHEN** любой другой пользователь вызывает `POST /users` или `PATCH /users/me` с текущим либо любым прошлым `nickname` удалённого аккаунта (в т.ч. в другом регистре/диакритике)
- **THEN** сервер возвращает `409 /errors/conflict` (`"User with nickname <переданное написание> already exists"`)

### REQ-USR-011. Матрица доступа к операциям домена `users` по реализованным ролям

- **Связь с AC:** `AC-02`, `AC-03`, `AC-04`, `AC-08`
- **Что меняется:** актуализируются допустимые коды ответа `POST /users` (`409` включая `nickname`), `GET /users/me` (`nickname_change_available_at`) и `PATCH /users/me` (`204` / `409` / `429`).

**Scenario Outline:** матрица доступа для изменённых маршрутов домена `users`
- **WHEN** вызывается `<operation>` от имени каждой реализованной роли
- **THEN** сервер отвечает согласно столбцу роли

**Examples:**

| operation | гость | залогиненный (владелец токена) | посторонний залогиненный |
|---|---|---|---|
| `POST /users` | `201` / `409` (`username`, `email`, `nickname`) | `201` / `409` (токен не участвует) | `201` / `409` (токен не участвует) |
| `GET /users/me` | `401 /errors/invalid-token` | `200` (включая `nickname_change_available_at`) | читает только свой профиль |
| `PATCH /users/me` | `401 /errors/invalid-token` | `204` / `409` / `429` (`Retry-After`) | меняет только свой профиль |

### REQ-SYS-003. Единый формат ошибок RFC 9457 Problem Details (`application/problem+json`)

- **Связь с AC:** `AC-04`, `AC-08`
- **Что меняется:** в `server/specs/system.md` расширяется `409 /errors/conflict` (`username` / `email` / `nickname`) и добавляется `429 /errors/too-many-requests` (`Too many requests`, `has_errors: нет`, опциональный заголовок `Retry-After` с целым числом секунд `>= 1`, обязательный для `REQ-USR-012`).
- **GIVEN** операция отклонена доменным ограничением частоты (`REQ-USR-012`)
- **WHEN** формируется HTTP-ответ
- **THEN** возвращается `429 Too Many Requests` (`application/problem+json`) с `type: "/errors/too-many-requests"`, `title: "Too many requests"`, `status: 429`, непустым `detail`, без поля `errors` и с заголовком `Retry-After` (целое число секунд `>= 1`)

### REQ-SYS-009. Правила сравнения строк в MySQL (`utf8mb4_0900_ai_ci` и `utf8mb4_0900_bin`)

- **Связь с AC:** `AC-01`, `AC-06`
- **Что меняется:** в перечень идентификаторов `utf8mb4_0900_ai_ci` с запретом крайних пробельных/невидимых символов (`NO PAD` / `x-no-edge-whitespace`) добавляется `nickname` (наряду с тегами).
- **GIVEN** сравнение строк в MySQL выполняется по `utf8mb4_0900_ai_ci` (`NO PAD`)
- **WHEN** проверяются уникальность и равенство `username`, `email`, `nickname`, тегов и истории имён
- **THEN** равенство и уникальность определяются на стороне MySQL (регистро- и диакритико-независимо), а для тегов и `nickname` крайние пробельные/невидимые символы отклоняются на входе API с `422`
