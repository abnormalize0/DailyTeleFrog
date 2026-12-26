# Домен `auth`: аутентификация, токены, сессии и конкурентность контура безопасности

Каноническая спецификация домена аутентификации бэкенда DailyTeleFrog (`as-is`).
HTTP-схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные решения — в [decisions/0003-token-based-auth.md](../decisions/0003-token-based-auth.md), [0007](../decisions/0007-input-rules.md), [0008](../decisions/0008-anonymous-user.md), [0009](../decisions/0009-api-atomicity.md), [0012](../decisions/0012-account-security.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md).
Связанные мутации аккаунта, отзывающие сессии (`PUT /users/me/password`, `DELETE /users/me`), и регистрация (`POST /users`) описаны в [users.md](users.md).

## Покрытие HTTP-операций (`auth`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `POST /auth/login` | `auth_login_post` | `none` | `REQ-AUTH-001`, `REQ-AUTH-002`, `REQ-AUTH-003`, `REQ-AUTH-008`, `REQ-AUTH-009` |
| `POST /auth/refresh` | `auth_refresh_post` | `none` | `REQ-AUTH-004`, `REQ-AUTH-003`, `REQ-AUTH-008`, `REQ-AUTH-009` |
| `POST /auth/logout` | `auth_logout_post` | `required` | `REQ-AUTH-005`, `REQ-AUTH-007`, `REQ-AUTH-008`, `REQ-AUTH-009` |
| `POST /auth/logout-all` | `auth_logout_all_post` | `required` | `REQ-AUTH-006`, `REQ-AUTH-007`, `REQ-AUTH-008` |

## Роли доступа и осознанно отложенные меры

Реализованные роли: **гость** (без токена) и **залогиненный пользователь** (валидный `access_token` активного аккаунта; владелец целевой сессии).
Нереализованные роли из `not-started` ADR (`0013` платный подписчик, `0015` соавтор, `0017` роли сообществ) — **не реализовано**.
Осознанно отложены по [0012](../decisions/0012-account-security.md): обнаружение повторного использования `refresh_token` (reuse detection), rate limiting на `/auth/login`, фоновая очистка просроченных токенов неактивных пользователей, проверка паролей по списку утёкших.

---

## Требования

### REQ-AUTH-001. Вход по `username` или `email` (правило XOR) и выпуск пары токенов (`POST /auth/login`)

- **GIVEN** существует активный (`is_deleted = false`) пользователь с известными `username`, `email` и `password`
- **WHEN** клиент отправляет `POST /auth/login` с `password` и ровно одним непустым ключом — либо `username`, либо `email` (оба сравниваются регистро- и диакритико-независимо по MySQL `utf8mb4_0900_ai_ci`)
- **THEN** сервер удаляет просроченные (`expires_at < now_ms`) токены этого пользователя, выпускает новую пару опаковых токенов `{"access_token", "refresh_token"}` и возвращает `200 OK`
- **AND** ранее выданные активные сессии пользователя на других устройствах сохраняются

**Scenario Outline:** валидация правила XOR идентификаторов и учётных данных в `POST /auth/login`
- **GIVEN** в БД есть активный пользователь `alice` (`alice@example.com`, пароль `valid_pass`) и мягко удалённый пользователь `deleted_user`
- **WHEN** клиент вызывает `POST /auth/login` с телом `<body>`
- **THEN** сервер возвращает HTTP `<status>`, `type: "<error_type>"` и `detail: "<detail>"`

**Examples:**

| body | status | error_type | detail |
|---|---|---|---|
| `{"username": "alice", "email": "alice@example.com", "password": "valid_pass"}` | 422 | `/errors/validation` | `User cannot log in with both username and email` (`errors` по `/username` и `/email`) |
| `{"username": "alice", "email": "", "password": "valid_pass"}` | 422 | `/errors/validation` | `User cannot log in with both username and email` |
| `{"password": "valid_pass"}` или `{"username": "", "password": "valid_pass"}` | 422 | `/errors/validation` | `User must log in with username or email` (`errors` по `/username` и `/email`) |
| `{"username": "alice", "password": "wrong"}` | 401 | `/errors/invalid-credentials` | `Incorrect login or password` |
| `{"username": "unknown", "password": "valid_pass"}` | 401 | `/errors/invalid-credentials` | `Incorrect login or password` |
| `{"username": "deleted_user", "password": "valid_pass"}` | 401 | `/errors/invalid-credentials` | `Incorrect login or password` |

### REQ-AUTH-002. Защита от timing-атак и перечисления аккаунтов при проверке пароля

- **GIVEN** пароли хранятся в БД в виде PBKDF2-HMAC-SHA256 хеша (`600 000` итераций, случайная соль `16` байт) и сравниваются за постоянное время
- **WHEN** выполняется проверка пароля (`POST /auth/login`, `DELETE /users/me`, `PUT /users/me/email`, `PUT /users/me/password`) для несуществующего либо мягко удалённого аккаунта
- **THEN** сервер всё равно вычисляет PBKDF2-HMAC-SHA256 против фиктивного хеша с тем же числом итераций (`600 000`)
- **AND** `POST /auth/login` возвращает одинаковый ответ `401 /errors/invalid-credentials` (`"Incorrect login or password"`) для неверного пароля, отсутствующего пользователя и удалённого аккаунта

### REQ-AUTH-003. Криптостойкость, сроки жизни, хеширование и разделение типов токенов

- **GIVEN** сервер выпускает `access_token` или `refresh_token`
- **WHEN** токен создаётся и сохраняется в БД
- **THEN** сырой токен представляет собой 64 случайных hex-символа (256 бит криптостойкой энтропии), а в БД хранится только его SHA-256 хеш (64 hex-символа); при проверке и отзыве входной токен хешируется до SQL-запроса (см. [0012](../decisions/0012-account-security.md))
- **AND** срок жизни составляет `3 600 000` мс (1 час) для `access_token` и `2 592 000 000` мс (30 дней) для `refresh_token`; токен считается истёкшим при `expires_at < now_ms`
- **AND** типы токенов не взаимозаменяемы: предъявление `refresh_token` в `Authorization: Bearer` и предъявление `access_token` в `POST /auth/refresh` возвращают `401 /errors/invalid-token` (`"Missing or invalid token"`)
- **AND** просроченные токены пользователя удаляются лениво только при успешных `POST /auth/login` и `POST /auth/refresh`, но не при ошибочных ответах (инвариант атомарности `REQ-SYS-008`)

### REQ-AUTH-004. Ротация токенов по `refresh_token` (`POST /auth/refresh`)

- **GIVEN** пользователь имеет действующий непросроченный `refresh_token` активного аккаунта
- **WHEN** клиент отправляет `POST /auth/refresh` с `{"refresh_token": "<token>"}` (заголовок `Authorization` не требуется)
- **THEN** сервер удаляет просроченные токены пользователя, отзывает переданный `refresh_token`, выпускает новую пару `{"access_token", "refresh_token"}` и возвращает `200 OK`
- **AND** повторное предъявление уже использованного `refresh_token` возвращает `401 /errors/invalid-token` (`"Missing or invalid token"`) и не изменяет состояние других активных сессий пользователя в БД
- **AND** несуществующий, пустой, истёкший `refresh_token` или `refresh_token` мягко удалённого аккаунта возвращает `401 /errors/invalid-token` (`"Missing or invalid token"`)

### REQ-AUTH-005. Завершение текущей сессии (`POST /auth/logout`)

- **GIVEN** авторизованный пользователь `alice` вызывает `POST /auth/logout` с заголовком `Authorization: Bearer <access_token>` и телом `{"refresh_token": "<token>"}`

**Scenario Outline:** поведение `POST /auth/logout` в зависимости от принадлежности `refresh_token`
- **WHEN** переданный `refresh_token` соответствует состоянию `<token_state>`
- **THEN** сервер возвращает HTTP `<status>`, `type: "<error_type>"`, `detail: "<detail>"`
- **AND** собственный `access_token` пользователя `alice` отозван: `<access_revoked>`, а `refresh_token` отозван: `<refresh_revoked>`

**Examples:**

| token_state | status | error_type | detail | access_revoked | refresh_revoked |
|---|---|---|---|---|---|
| действующий `refresh_token` пользователя `alice` | 204 | — | — | да | да |
| отсутствующий / уже отозванный / ротированный `refresh_token` | 204 | — | — | да | нет (уже отсутствует) |
| существующий `refresh_token` другого пользователя `bob` (в т.ч. истёкший) | 403 | `/errors/forbidden` | `Cannot revoke another user's refresh token` | нет (откат транзакции) | нет |
| невалидный или отсутствующий `access_token` в `Authorization` | 401 | `/errors/invalid-token` | `Missing or invalid token` | — | нет |

- **AND** другие активные сессии `alice` на иных устройствах не затрагиваются

### REQ-AUTH-006. Завершение всех сессий пользователя (`POST /auth/logout-all`)

- **GIVEN** авторизованный пользователь `alice` имеет одну или несколько активных пар `(access_token, refresh_token)`
- **WHEN** `alice` отправляет `POST /auth/logout-all` с валидным `Authorization: Bearer <access_token>` без query-параметров и тела
- **THEN** сервер удаляет все access- и refresh-токены `alice` (включая текущий токен) и возвращает `204 No Content`
- **AND** последующие запросы с любым из прежних `access_token` или `refresh_token` (включая повторный `POST /auth/logout-all`) возвращают `401 /errors/invalid-token`

### REQ-AUTH-007. Обязательная и опциональная авторизация по `Authorization: Bearer`

**Scenario Outline:** разбор заголовка `Authorization` для режимов `required` и `optional`
- **GIVEN** маршрут использует режим авторизации `<auth_mode>`
- **WHEN** клиент передаёт заголовок `Authorization` со значением `<header>`
- **THEN** результат проверки равен `<outcome>`

**Examples:**

| auth_mode | header | outcome |
|---|---|---|
| `required` | заголовок отсутствует | `401 /errors/invalid-token` (`"Missing or invalid token"`) |
| `required` | пустой, без префикса `"Bearer "` (включая `"bearer ..."`, `"Basic ..."`, `"Bearer"`, `"Bearer "`), неизвестный, истёкший или от удалённого аккаунта | `401 /errors/invalid-token` (`"Missing or invalid token"`) |
| `required` | `"Bearer <valid_access_token>"` активного пользователя | доступ разрешён от имени владельца токена |
| `optional` | заголовок отсутствует | доступ разрешён как гость (см. [0008](../decisions/0008-anonymous-user.md)) |
| `optional` | заголовок присутствует, но пустой, без `"Bearer "`, с неизвестным/истёкшим токеном или токеном удалённого аккаунта | `401 /errors/invalid-token` (тихий откат к гостю запрещён) |
| `optional` | `"Bearer <valid_access_token>"` активного пользователя | доступ разрешён от имени владельца токена |

### REQ-AUTH-008. Сериализация и строковые блокировки (`FOR UPDATE` / `FOR SHARE`) в контуре Auth и аккаунта

- **GIVEN** сервер работает на уровне изоляции `READ COMMITTED` (`REQ-SYS-008`)
- **WHEN** выполняются конкурирующие операции контура Auth и безопасности аккаунта одного пользователя
- **THEN** применяются строковые блокировки строго по первичному ключу (`PRIMARY KEY`) записи пользователя:
  - **Эксклюзивная блокировка `FOR UPDATE` с перепроверкой токена под блокировкой:** `POST /auth/refresh`, `POST /auth/logout`, `POST /auth/logout-all`, `PATCH /users/me`, `DELETE /users/me`, `PUT /users/me/email`, `PUT /users/me/password`.
  - **Разделяемая блокировка `FOR SHARE` строго по `PRIMARY KEY`:** `POST /auth/login`; при входе по `email` пользователь сначала находится без блокировки, затем запись блокируется по `PRIMARY KEY` с перепроверкой совпадения `email` и `is_deleted = false` — это предотвращает дедлок со сменой email и не блокирует параллельные входы одного пользователя.
- **AND** гарантируются исходы гонок (см. [0009](../decisions/0009-api-atomicity.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md)):
  - при параллельных `POST /auth/refresh` с одним `refresh_token` побеждает ровно один запрос (`200`), остальные получают `401 /errors/invalid-token`, в БД остаётся ровно один новый токен;
  - если отзыв сессий (`logout`, `logout-all`, `PUT /users/me/password`, `DELETE /users/me`) завершился раньше — конкурирующие `refresh`, `PATCH /users/me`, `PUT /users/me/email`, `PUT /users/me/password`, `DELETE /users/me` с прежним токеном перепроверяют его под `FOR UPDATE` и получают `401 /errors/invalid-token`, не изменяя БД;
  - если `login` или `refresh` начал выпуск токенов до полного отзыва (`logout-all`, смена пароля, удаление аккаунта), отзыв всех сессий дожидается снятия блокировки `FOR SHARE`/`FOR UPDATE` и удаляет в том числе только что выпущенные токены (итог в БД: 0 токенов);
  - если `PUT /users/me/email` сменил email до завершения `POST /auth/login` по старому email — вход получает `401 /errors/invalid-credentials`.

### REQ-AUTH-009. Защитный потолок длины полей аутентификации (`1024` символа)

- **GIVEN** глобальный лимит тела запроса равен `2 МиБ` (`REQ-SYS-004`)
- **WHEN** клиент передаёт строковые поля аутентификации или подтверждения текущего пароля (`username`, `email`, `password` в `POST /auth/login`; `refresh_token` в `POST /auth/refresh` и `POST /auth/logout`; `password` в `DELETE /users/me` и `PUT /users/me/email`; `previous_password` в `PUT /users/me/password`)
- **THEN** форматные правила и минимальная длина к ним не применяются (чтобы не раскрывать политику паролей и не ломать вход существующих аккаунтов), но действует единый защитный потолок `1024` символа (см. [0007](../decisions/0007-input-rules.md))
- **AND** при длине `> 1024` символов запрос отклоняется с `422 /errors/validation` (`"must be at most 1024 characters"`) до вычисления хешей и обращений к MySQL
