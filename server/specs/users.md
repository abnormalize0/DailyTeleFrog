# Домен `users`: аккаунты, профиль, связи пользователей и тегов, рейтинг и мягкое удаление

Каноническая спецификация пользовательского домена бэкенда DailyTeleFrog (`as-is`).
HTTP-схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные решения — в [decisions/0005-soft-delete.md](../decisions/0005-soft-delete.md), [0007](../decisions/0007-input-rules.md), [0009](../decisions/0009-api-atomicity.md), [0012](../decisions/0012-account-security.md), [0014](../decisions/0014-feeds-rating-and-ignore-list.md), [0019](../decisions/0019-accepted-risks-and-open-backlog.md), [0021](../decisions/0021-unified-subscription-blacklist-tables.md), [0024](../decisions/0024-subscriptions-and-blacklists-rest-api.md), [0032](../decisions/0032-content-limits-blocks-and-server-preview.md), [0034](../decisions/0034-nickname-uniqueness-and-cooldown.md).

## Покрытие HTTP-операций (`users`, `tags`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `POST /users` | `users_post` | `none` | `REQ-USR-001`, `REQ-USR-011`, `REQ-USR-012` |
| `GET /users/me` | `users_me_get` | `required` | `REQ-USR-002`, `REQ-USR-009`, `REQ-USR-011`, `REQ-USR-012` |
| `PATCH /users/me` | `users_me_patch` | `required` | `REQ-USR-003`, `REQ-USR-011`, `REQ-USR-012` |
| `DELETE /users/me` | `users_me_delete` | `required` | `REQ-USR-006`, `REQ-USR-010`, `REQ-USR-011` |
| `PUT /users/me/email` | `users_me_email_put` | `required` | `REQ-USR-004`, `REQ-USR-011` |
| `PUT /users/me/password` | `users_me_password_put` | `required` | `REQ-USR-005`, `REQ-USR-011` |
| `PUT /users/{username}/subscription` | `users_subscription_put` | `required` | `REQ-USR-007`, `REQ-USR-011` |
| `DELETE /users/{username}/subscription` | `users_subscription_delete` | `required` | `REQ-USR-007`, `REQ-USR-011` |
| `PUT /users/{username}/blacklist` | `users_blacklist_put` | `required` | `REQ-USR-007`, `REQ-USR-011` |
| `DELETE /users/{username}/blacklist` | `users_blacklist_delete` | `required` | `REQ-USR-007`, `REQ-USR-011` |
| `PUT /tags/subscription` | `tags_subscription_put` | `required` | `REQ-USR-008`, `REQ-USR-011` |
| `DELETE /tags/subscription` | `tags_subscription_delete` | `required` | `REQ-USR-008`, `REQ-USR-011` |
| `PUT /tags/blacklist` | `tags_blacklist_put` | `required` | `REQ-USR-008`, `REQ-USR-011` |
| `DELETE /tags/blacklist` | `tags_blacklist_delete` | `required` | `REQ-USR-008`, `REQ-USR-011` |

## Роли доступа

Реализованные роли: **гость** (доступна только регистрация `POST /users`), **залогиненный пользователь** (владелец токена для `/users/me*` и инициатор связей `/users/{username}/*`, `/tags/*`), **пользователь с игнор-листом** (управляет чёрным списком авторов и тегов через `/blacklist`). Публичного маршрута `GET /users/{username}` нет — чужие публичные данные отдаются только через `author_preview` в статьях и комментариях.
Нереализованные роли и механизмы из `not-started` / `partial` ADR: платный подписчик (`0013`, `0014`, `0015`), бан от автора (`0016`), роли сообществ (`0017`), закладки и выбор стартовой ленты (`0014`) — **не реализовано**.

---

## Требования

### REQ-USR-001. Регистрация пользователя (`POST /users`)

- **GIVEN** клиент отправляет `POST /users` с валидным JSON-телом (`username`: 3–32 символа, только строчные латинские буквы, цифры, `_` и `-`; `nickname`: 1–32 видимых символа без управляющих и без ведущих/хвостовых пробельных и невидимых символов `x-no-edge-whitespace`, внутренние пробелы вроде `"Жаба 🐸"` и `"two words"` допустимы; `email`: до 255 символов формата `имя@домен.зона` без пробелов и управляющих символов; `password`: 8–128 символов; опциональные `avatar`: `""` или HTTP(S) URL до 2048 символов; `description`: до 1024 символов, многострочный, по умолчанию `""`)
- **WHEN** `username`, `email` и `nickname` свободны среди всех аккаунтов (включая мягко удалённые) и всех закреплённых прошлых `nickname` (сравнение по MySQL `utf8mb4_0900_ai_ci`, см. [0034](../decisions/0034-nickname-uniqueness-and-cooldown.md))
- **THEN** сервер атомарно создаёт аккаунт с `username` в нижнем регистре, PBKDF2-HMAC-SHA256 хешем пароля (`REQ-AUTH-002`), серверным `creation_date` (мс с 1970 года), `is_deleted = false`, пустой `name_history`, `nickname_change_available_at = null` и вечным закреплением стартового `nickname` за аккаунтом
- **AND** возвращает `201 Created` с телом `{"username": "<username>"}` без заголовка `Location` и без выдачи токенов (вход выполняется отдельно через `POST /auth/login`); при сбое последней записи транзакция откатывается (`0` новых строк, `REQ-SYS-008`)

- **GIVEN** `nickname` содержит ведущий или хвостовой пробельный либо невидимый символ (`" Frog"`, `"Frog "`, `"Frog\u200b"`, `"\u3164Frog"`)
- **WHEN** выполняется `POST /users`
- **THEN** сервер возвращает `422 /errors/validation` с `errors: [{"pointer": "/nickname", "detail": "must not have leading or trailing whitespace"}]`

- **GIVEN** `username`, `email` или `nickname` уже занят существующим (в т.ч. мягко удалённым, прошлым ником другого аккаунта или отличающимся регистром/диакритикой по `utf8mb4_0900_ai_ci`) пользователем
- **WHEN** выполняется `POST /users` (включая параллельную гонку на уровне `1062 ER_DUP_ENTRY`)
- **THEN** сервер откатывает транзакцию и возвращает `409 /errors/conflict` с `detail` для первого/сработавшего поля в порядке `username` → `email` → `nickname`:
  - `"User with username <username> already exists"`,
  - `"User with email <email> already exists"`,
  - `"User with nickname <nickname> already exists"`
- **AND** при нераспознанном ключе `1062` ошибка не маскируется запасным общим текстом `409` и приводит к `500 /errors/internal-error`

### REQ-USR-002. Выборочное чтение собственного профиля (`GET /users/me`)

- **GIVEN** авторизованный пользователь вызывает `GET /users/me?requested_data=...` (обязательный повторяемый query-параметр, до `12` допустимых полей из набора: `nickname`, `email`, `name_history`, `avatar`, `sub_tags`, `blocked_tags`, `sub_users`, `blocked_users`, `description`, `creation_date`, `rating`, `nickname_change_available_at`)
- **WHEN** запрос валиден
- **THEN** сервер дедуплицирует `requested_data` и возвращает `200 OK` с JSON-объектом, содержащим ровно запрошенные ключи (причём `avatar`, `description` и `nickname_change_available_at` сохраняют явный `null`, а не отбрасываются)
- **AND** `nickname_change_available_at` равен Unix-timestamp в миллисекундах (`int > now`), если действует 7-дневное ограничение смены `nickname`, либо `null`, если пользователь ещё не менял `nickname` или срок ограничения истёк (`<= now`)
- **AND** при одновременном запросе пары `sub_users`+`blocked_users` или `sub_tags`+`blocked_tags` чтение выполняется за один SQL-запрос (единый MVCC-снимок под `READ COMMITTED`, исключающий попадание одной цели в оба списка)
- **AND** списки `sub_users` / `blocked_users` содержат `username` в нижнем регистре; `name_history` содержит прошлые `nickname` без порядка и дубликатов (текущий `nickname` попадает туда только если пользователь ранее уходил с него и затем вернулся)

### REQ-USR-003. Частичное обновление профиля и история имён (`PATCH /users/me`)

- **GIVEN** авторизованный пользователь отправляет `PATCH /users/me` с JSON-объектом, содержащим любое подмножество полей `nickname`, `avatar`, `description` (валидный пустой объект `{}` допустим как no-op; валидация `nickname` идентична `REQ-USR-001`, включая `x-no-edge-whitespace: true`; поля `email`, `sub-tags`, `blocked-tags`, `sub-users`, `blocked-users` отклоняются с `422 unknown field`)
- **WHEN** запрос проходит валидацию и получает блокировку `FOR UPDATE` на записи пользователя (`REQ-AUTH-008`)
- **THEN**:
  - при передаче `nickname` применяются правила и приоритет ошибок `REQ-USR-012` (`429 /errors/too-many-requests` с заголовком `Retry-After` проверяется до `409 /errors/conflict`);
  - при ошибке `429`, `409` или сбое последней записи в БД вся транзакция откатывается атомарно (`REQ-SYS-008`);
  - при успехе (`204 No Content`) обновляются только переданные поля (остальные не меняются; пустой `avatar: ""` сбрасывает ссылку); при изменении написания `nickname` прежнее значение добавляется в `name_history` (уникальность пары `(username, old_name)` по `utf8mb4_0900_ai_ci`, возврат к ранее использованному нику не вызывает `500`; повторная передача точно такого же `nickname` запись в историю не добавляет, а смена только регистра/диакритики записывает прежнее написание в историю без запуска таймера); при переходе на другой `nickname` новое имя навсегда закрепляется за пользователем и устанавливается `nickname_change_available_at = now + 7d`;
  - два параллельных `PATCH /users/me` одного пользователя с разными новыми `nickname` сериализуются через `FOR UPDATE` (`REQ-AUTH-008`): первый завершается `204` и выставляет 7-дневный таймер, второй видит активный таймер под `READ COMMITTED` и завершается `429 /errors/too-many-requests`; запись после отзыва токена по-прежнему отклоняется с `401`.

### REQ-USR-004. Смена email с подтверждением паролем (`PUT /users/me/email`)

- **GIVEN** авторизованный пользователь отправляет `PUT /users/me/email` с `password` (`<= 1024` символов) и `email` (до 255 символов формата `имя@домен.зона`)
- **WHEN** запись пользователя заблокирована через `FOR UPDATE` (`REQ-AUTH-008`)
- **THEN**:
  - при неверном `password` возвращается `403 /errors/forbidden` (`"Incorrect password"`), email не меняется;
  - если `email` занят другим пользователем (в т.ч. удалённым или в другом регистре/диакритике по `utf8mb4_0900_ai_ci`, включая гонку параллельных `PUT /users/me/email` и `POST /users`), возвращается `409 /errors/conflict` (`"User with email <email> already exists"`);
  - если `email` свободен или принадлежит самому вызывающему (идемпотентность `PUT`, в т.ч. в другом регистре), email обновляется и возвращается `204 No Content`;
  - открытые сессии пользователя при смене email **не отзываются** (см. [0012](../decisions/0012-account-security.md)).

### REQ-USR-005. Смена пароля с отзывом всех сессий (`PUT /users/me/password`)

- **GIVEN** авторизованный пользователь отправляет `PUT /users/me/password` с `previous_password` (`<= 1024` символов) и `new_password` (8–128 символов)
- **WHEN** запись пользователя заблокирована через `FOR UPDATE` (`REQ-AUTH-008`)
- **THEN**:
  - при неверном `previous_password` возвращается `403 /errors/forbidden` (`"Incorrect password"`), пароль и токены не меняются;
  - при верном `previous_password` сохраняется новый PBKDF2-HMAC-SHA256 хеш, атомарно отзываются все access- и refresh-токены пользователя (включая текущий токен, `REQ-AUTH-008`) и возвращается `204 No Content`;
  - последующие запросы со старыми токенами возвращают `401 /errors/invalid-token`, а вход по старому паролю — `401 /errors/invalid-credentials`.

### REQ-USR-006. Мягкое удаление аккаунта (`DELETE /users/me`)

- **GIVEN** авторизованный пользователь отправляет `DELETE /users/me` с `{"password": "<password>"}`
- **WHEN** запись пользователя заблокирована через `FOR UPDATE` (`REQ-AUTH-008`)
- **THEN**:
  - при неверном `password` возвращается `403 /errors/forbidden` (`"Incorrect password"`), аккаунт, связи и токены не меняются;
  - при верном `password` атомарно выполняются: установка `is_deleted = true`, удаление всех входящих подписок и блокировок других пользователей на этот аккаунт (у других пользователей аккаунт пропадает из `sub_users` и `blocked_users`), отзыв всех access- и refresh-токенов пользователя, ответ `204 No Content`;
  - собственные исходящие связи, реакции, статьи и комментарии удалённого пользователя остаются в БД;
  - `username`, `email`, текущий `nickname` и все ранее использованные аккаунтом `nickname` остаются занятыми навсегда (`POST /users`, `PUT /users/me/email` и `PATCH /users/me` других пользователей с ними дают `409`, см. [0034](../decisions/0034-nickname-uniqueness-and-cooldown.md));
  - вход через `POST /auth/login` даёт `401 /errors/invalid-credentials`, любые прежние токены (включая повторный `DELETE /users/me`) дают `401 /errors/invalid-token`, а попытки других пользователей подписаться/заблокировать/отписаться/разблокировать его дают `404 /errors/not-found`.

### REQ-USR-007. Взаимоисключающие подписки и чёрный список пользователей (`/users/{username}/subscription`, `/users/{username}/blacklist`)

- **GIVEN** авторизованный пользователь `alice` вызывает `PUT` или `DELETE` на `/users/{username}/subscription` или `/users/{username}/blacklist` (без query-параметров и тела; `{username}` проверяется на отсутствие `\x00` и валидный UTF-8, сравнение регистронезависимо по `utf8mb4_0900_ai_ci`)
- **WHEN** выполняется операция над взаимоисключающей связью пользователя (составной `PRIMARY KEY`, бинарная `utf8mb4_0900_bin` и `CHECK`-ограничение типа связи в MySQL, см. [0021](../decisions/0021-unified-subscription-blacklist-tables.md))

**Scenario Outline:** поведение операций подписки и блокировки пользователя
- **WHEN** `alice` вызывает `<method> /users/<target>/<kind>` при наличии противоположной связи `<had_opposite>`
- **THEN** сервер возвращает HTTP `<status>`, `type: "<error_type>"` и итоговое состояние связи равно `<result_state>`

**Examples:**

| method | target | kind | had_opposite | status | error_type | result_state |
|---|---|---|---|---|---|---|
| `PUT` | активный `bob` (или `BOB`) | `subscription` | нет / `blacklist` | 204 | — | `subscription` (атомарный upsert, прежний `blacklist` снят) |
| `PUT` | активный `bob` | `blacklist` | нет / `subscription` | 204 | — | `blacklist` (прежняя `subscription` снята) |
| `DELETE` | активный `bob` | `subscription` | нет / `blacklist` | 204 | — | `subscription` снята (или не было); `blacklist` не затронут |
| `DELETE` | активный `bob` | `blacklist` | нет / `subscription` | 204 | — | `blacklist` снят (или не было); `subscription` не затронута |
| `PUT` | `alice` (сама на себя) | `subscription` или `blacklist` | — | 403 | `/errors/forbidden` | без изменений (`"User cannot subscribe to or block themselves"`) |
| `DELETE` | `alice` (сама на себя) | `subscription` или `blacklist` | — | 204 | — | без изменений (идемпотентный no-op) |
| `PUT` / `DELETE` | несуществующий или мягко удалённый пользователь | `subscription` или `blacklist` | — | 404 | `/errors/not-found` | без изменений |

- **AND** повторный `PUT` того же типа связи идемпотентен (`204`), а одновременное существование подписки и блокировки на одного пользователя невозможно на уровне `PRIMARY KEY` MySQL

### REQ-USR-008. Взаимоисключающие подписки и чёрный список тегов (`/tags/subscription`, `/tags/blacklist`)

- **GIVEN** авторизованный пользователь вызывает `PUT` или `DELETE` на `/tags/subscription?tag=<tag>` или `/tags/blacklist?tag=<tag>` (без тела; `tag` обязателен: до 64 символов, хотя бы один видимый символ `x-not-blank`, без управляющих символов `\x00-\x1f\x7f`, без ведущих и хвостовых пробельных/невидимых символов `x-no-edge-whitespace`; внутренние пробелы и спецсимволы вроде `/` и `?` допустимы)
- **WHEN** выполняется операция над взаимоисключающей связью с тегом (составной `PRIMARY KEY` по `(username, tag)` с `utf8mb4_0900_ai_ci`, тип связи с `utf8mb4_0900_bin` и `CHECK`)
- **THEN**:
  - `PUT /tags/subscription` идемпотентно устанавливает подписку атомарным upsert, автоматически снимая существующую блокировку этого тега (в т.ч. отличающуюся регистром или диакритикой по `utf8mb4_0900_ai_ci`), ответ `204 No Content`;
  - `PUT /tags/blacklist` симметрично устанавливает блокировку, снимая подписку, ответ `204 No Content`;
  - `DELETE /tags/subscription` и `DELETE /tags/blacklist` идемпотентно удаляют только указанный тип связи, не затрагивая противоположный и не требуя предварительного существования связи, ответ `204 No Content`;
  - невалидный `tag` (отсутствует, пустой/невидимый, `> 64` символов, управляющие символы, крайние пробелы/невидимые символы) отклоняется с `422 /errors/validation` по `/tag`.

### REQ-USR-009. Расчёт рейтинга (кармы) пользователя (`GET /users/me?requested_data=rating`)

- **GIVEN** существует активный пользователь (в т.ч. без статей, комментариев или реакций)
- **WHEN** запрашивается `rating` в `GET /users/me`
- **THEN** рейтинг вычисляется на лету за один SQL-запрос (единый MVCC-снимок под `READ COMMITTED`) по формуле:
  `(likes - dislikes по активным статьям автора) + (likes - dislikes по активным комментариям автора в активных статьях)`
- **AND** у пользователя без активных статей и комментариев (либо без реакций на них) рейтинг равен `0`
- **AND** реакции на мягко удалённые статьи, мягко удалённые комментарии и комментарии внутри мягко удалённых статей в рейтинг не входят; реакции, поставленные позднее удалёнными пользователями, сохраняются в расчёте (см. [0005](../decisions/0005-soft-delete.md))

### REQ-USR-010. Публичная проекция `author_preview`

- **GIVEN** бэкенд формирует `author_preview` для статьи (`GET /articles/popular`, `GET /articles/new`, `GET /articles/personal`, `GET /articles/{id}`) или комментария (`GET /articles/{id}`, `GET /comments/{id}`)
- **WHEN** аккаунт автора активен (`is_deleted = false`)
- **THEN** возвращается объект `{"avatar": str | None, "nickname": str, "description": str | None, "username": str (lower), "is_deleted": false}`
- **WHEN** аккаунт автора мягко удалён (`is_deleted = true`)
- **THEN** возвращается строго обезличенная заглушка `{"is_deleted": true}` без `username`, `nickname`, `avatar` и `description`

### REQ-USR-011. Матрица доступа к операциям домена `users` по реализованным ролям

**Scenario Outline:** доступ к эндпоинтам домена `users` и `tags`
- **GIVEN** активен целевой аккаунт (при необходимости для операций с `{target}`)
- **WHEN** вызывается операция `<operation>` от имени каждой реализованной роли из столбцов таблицы
- **THEN** сервер отвечает согласно соответствующему столбцу роли

**Examples:**

| operation | гость | залогиненный (владелец токена) | посторонний залогиненный |
|---|---|---|---|
| `POST /users` | `201` (при валидных уникальных `username`, `email`, `nickname`) / `409` | `201` / `409` (токен не участвует) | `201` / `409` (токен не участвует) |
| `GET /users/me` | `401 /errors/invalid-token` | `200` (только свой профиль, включая `nickname_change_available_at`) | читает только свой профиль, не чужой |
| `PATCH /users/me` | `401 /errors/invalid-token` | `204` (только свой профиль) / `409` / `429` (`Retry-After`) | меняет только свой профиль |
| `PUT /users/me/email` | `401 /errors/invalid-token` | `204` (при верном пароле) / `403` | меняет только свой email |
| `PUT /users/me/password` | `401 /errors/invalid-token` | `204` (при верном пароле) / `403` | меняет только свой пароль |
| `DELETE /users/me` | `401 /errors/invalid-token` | `204` (при верном пароле) / `403` | удаляет только свой аккаунт |
| `PUT /users/{target}/subscription\|blacklist` | `401 /errors/invalid-token` | `403` (если `target == me`) | `204` (если `target` активен) / `404` |
| `DELETE /users/{target}/subscription\|blacklist` | `401 /errors/invalid-token` | `204` (no-op на себя) | `204` (если `target` активен) / `404` |
| `PUT\|DELETE /tags/subscription\|blacklist` | `401 /errors/invalid-token` | `204` (свой список тегов) | `204` (свой список тегов) |

### REQ-USR-012. Серверный контракт вечного закрепления `nickname` и 7-дневного ограничения смены

- **Продуктовые правила и UX-сценарии:** [decisions/0034-nickname-uniqueness-and-cooldown.md](../decisions/0034-nickname-uniqueness-and-cooldown.md)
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
