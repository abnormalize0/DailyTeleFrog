# Design: 0172. Уникальность `nickname`, вечное закрепление и ограничение частоты смены

## 1. Архитектура по слоям

### `src/db/scheme/`
- **`server/src/db/scheme/user.py` (`User`):**
  - Заменить безымянный `unique=True` на `email` и добавить уникальность `nickname` через явные `UniqueConstraint` в `__table_args__`:
    - `UniqueConstraint("email", name="uq_users_email")`,
    - `UniqueConstraint("nickname", name="uq_users_nickname")`.
    Явные стабильные имена ограничений гарантируют детерминированное определение конфликтующего поля при MySQL `1062 ER_DUP_ENTRY` в `POST /users`.
  - Добавить колонку `nickname_change_available_at: Mapped[int | None] = mapped_column(BigInteger, default=None)` — timestamp в мс с 1970 года, до которого запрещена смена `nickname` на другой (`None` до первой смены).
- **`server/src/db/scheme/user_nickname.py` (`UserNickname`, таблица `user_nicknames`):**
  - Хранит **все** когда-либо занятые пользователем `nickname` (стартовый при регистрации + все последующие), обеспечивая вечное закрепление текущих и прошлых ников на уровне MySQL (`utf8mb4_0900_ai_ci`):
    - `nickname: Mapped[str] = mapped_column(String(NICKNAME_MAX_LENGTH), primary_key=True)` (использует ту же общую константу `NICKNAME_MAX_LENGTH = 32` из `scheme/base.py`);
    - `username: Mapped[str] = mapped_column(ForeignKey("users.username", ondelete="CASCADE"), index=True)`.
  - При мягком удалении пользователя (`users.is_deleted = True`) строка `users` не удаляется, поэтому все записи пользователя в `user_nicknames` остаются навсегда (а при физическом удалении в тестах/миграциях очищаются каскадно).
  - Существующая таблица `user_name_history` сохраняет свой прежний контракт и состав (`old_name` — только прошлые ники для `GET /users/me?requested_data=name_history`, включая повторно использованные; совместимо со всеми тестами истории имён).
- **`server/src/db/scheme/__init__.py`:** экспортировать `UserNickname`.

### `src/config.py` и `src/request_status.py`
- **`server/src/config.py`:** добавить `nickname_change_cooldown_ms = 7 * 24 * 60 * 60 * 1000` (7 дней в мс, рядом с `access_token_lifetime_ms` и `refresh_token_lifetime_ms`).
- **`server/src/request_status.py`:**
  - Добавить `ErrorType.TooManyRequests = enum.auto()`.
  - Добавить в `Status` опциональный параметр `retry_after: int | None = None` и свойство `retry_after` со строгой проверкой инвариантов в `_validate_error_status`:
    - для `OK` всегда `None`;
    - при не-`None` допустим только `ErrorType.TooManyRequests` и строго положительный `int` (`type(retry_after) is int and retry_after >= 1`, без `bool`).

### `src/api/errors.py` и `src/api/openapi.py`
- **`server/src/api/errors.py`:**
  - Добавить в `ERROR_HTTP_MAP`: `ErrorType.TooManyRequests: ("too-many-requests", "Too many requests", 429)`.
  - В `problem_response(status)`: если `status.retry_after is not None`, выставлять HTTP-заголовок `Retry-After: str(status.retry_after)`.
- **`server/src/api/openapi.py`:**
  - В `_build_error_responses`: для статуса `429` добавлять заголовок `Retry-After` (`schema: {"type": "integer", "minimum": 1}`, описание на английском/русском в стиле спецификации).

### `src/db/rows.py` и `src/db/user.py`
- **`server/src/db/rows.py`:**
  - Добавить хелпер `extract_duplicate_key_name(exc: IntegrityError) -> str | None`, который проверяет `is_duplicate_entry_error(exc)` и извлекает имя ключа из конца строки `exc.orig.args[1]` строго заякоренным паттерном `r"for key '([^']+)'$"` (чтобы пользовательский `nickname`, содержащий подстроку `for key '`, не мог исказить распознавание ключа).
- **`server/src/db/user.py`:**
  - Добавить `get_username_by_nickname(session, nickname) -> str | None`: ищет владельца `nickname` в `user_nicknames`, а при отсутствии (на случай прямой вставки `user_row()` в unit-тестах) — в `users.nickname`.
  - **`add_user`:**
    1. Предварительные проверки в порядке `username` → `email` → `nickname` (каждая возвращает `409` с точным `"User with <field> <value> already exists"`).
    2. Вставка `scheme.User(...)` + `session.flush()` с перехватом `IntegrityError`:
       - не `1062` → `raise`;
       - разбор ключа `extract_duplicate_key_name(exc)`:
         - `PRIMARY` / `users.PRIMARY` → `"User with username {username} already exists"`;
         - `uq_users_email` / `users.uq_users_email` → `"User with email {email} already exists"`;
         - `uq_users_nickname` / `users.uq_users_nickname` → `"User with nickname {nickname} already exists"`;
         - иначе (нераспознанный ключ) → пробросить исходный `IntegrityError` наверх (`500 Unexpected error`, без тихого запасного текста, чтобы любое расхождение имён ключей или формата MySQL сразу ловилось тестами и логами).
    3. Вставка `scheme.UserNickname(nickname=nickname, username=username)` + `session.flush()` с перехватом `IntegrityError`:
       - не `1062` → `raise`;
       - `1062` на таблице `user_nicknames` однозначно означает конфликт по `nickname` → `"User with nickname {nickname} already exists"` (откат `users` выполняет API-метод через `session.rollback()`).
  - **`update_nickname`:**
    1. Одиночный `SELECT` к `users`: выбрать `(scheme.User, (scheme.User.nickname == nickname).label("is_same_ci"))` по `username == username` и `is_deleted IS FALSE`. Если не найден → `NotFound`.
    2. Если `user.nickname == nickname` (точное совпадение): вернуть `Status.ok()` без записей и без проверки/изменения таймера.
    3. Если `bool(is_same_ci)` (равны по `utf8mb4_0900_ai_ci`, но отличаются регистром/диакритикой, например `"Frog"` → `"frog"`, `"Еж"` → `"Ёж"`):
       - таймер **не проверяется и не изменяется**;
       - `add_if_missing(session, scheme.UserNameHistory, username=username, old_name=user.nickname)`;
       - `user.nickname = nickname`;
       - `session.flush()`;
       - вернуть `Status.ok()`.
    4. Если `is_same_ci` ложно (смена на другой `nickname`, включая возврат к собственному прошлому):
       - **Проверка таймера (`429` до `409`):** `now_ms = round(time.time() * 1000)`. Если `user.nickname_change_available_at is not None and now_ms < user.nickname_change_available_at`, вычислить целочисленно `retry_after = (user.nickname_change_available_at - now_ms + 999) // 1000` (без float, гарантированно `>= 1`) и вернуть `Status.error(ErrorType.TooManyRequests, "Nickname can only be changed once every 7 days", retry_after=retry_after)`.
       - **Проверка владельца в `user_nicknames`:** `owner = session.query(scheme.UserNickname.username).where(scheme.UserNickname.nickname == nickname).scalar()`. Если `owner is not None and owner.lower() != username` → `409` `"User with nickname {nickname} already exists"`.
       - **Запись истории и обновление `users` (строго ДО вставки в `user_nicknames`, см. §2 о порядке блокировок):**
         - `old_nickname = user.nickname`
         - `add_if_missing(session, scheme.UserNameHistory, username=username, old_name=old_nickname)`
         - `user.nickname = nickname`
         - `user.nickname_change_available_at = now_ms + config.nickname_change_cooldown_ms`
         - `session.flush()` (при `1062` → `409` `"User with nickname {nickname} already exists"`).
       - **Закрепление в `user_nicknames` (если `owner is None`):**
         - `add_if_missing(session, scheme.UserNickname, nickname=old_nickname, username=username)` (страховка, если пользователь был вставлен напрямую через `user_row()` в unit-тесте без `add_user`);
         - `session.add(scheme.UserNickname(nickname=nickname, username=username))`;
         - `session.flush()` (при `1062` → `409` `"User with nickname {nickname} already exists"`).
       - Вернуть `Status.ok()`.
  - **`get_scalar_fields`:**
    - Добавить `"nickname_change_available_at": scheme.User.nickname_change_available_at` в `_USER_SCALAR_COLUMNS`.
    - Если `"nickname_change_available_at"` запрошено и `value is not None` и `value <= round(time.time() * 1000)`, нормализовать в `None` (менять ник можно прямо сейчас).

### `src/backend.py`, `src/api/schemas/users.py` и `src/api/routes/`
- **`server/src/backend.py` (`get_user_data`):** пробросить `"nickname_change_available_at"` из `scalar_values`.
- **`server/src/api/schemas/users.py`:**
  - В `_NicknameStr`: добавить `"x-no-edge-whitespace": True` в `json_schema_extra` и `AfterValidator(make_no_edge_whitespace_validator())` (переиспользуется общий валидатор из `src/api/schemas/base.py`, как для тегов в `ADR 0007`).
  - В `UserDataField`: добавить `"nickname_change_available_at"`.
  - В `UserMeDataResponse`: добавить `nickname_change_available_at: int | None = Field(default=None, json_schema_extra={"nullable_response": True})`.
- **`server/src/api/routes/users.py`:** обновить докстринг `api_users_post` (конфликт по `nickname`, вечное закрепление, `x-no-edge-whitespace`).
- **`server/src/api/routes/users_me.py`:**
  - В `RouteContract` для `PATCH /users/me`: добавить `error_types=(ErrorType.Conflict, ErrorType.TooManyRequests)`.
  - Обновить докстринги `api_users_me_get` (`nickname_change_available_at`), `api_users_me_patch` (`409`, `429` с `Retry-After`, 7-дневный таймер, вечное закрепление) и `api_users_me_delete` (текущий и прошлые `nickname` остаются занятыми).

## 2. Жизненный цикл транзакции и конкурентность

- Граница транзакции: единый `with get_session() as session:` в `api_users_post` и `api_users_me_patch`; любой `status.is_error` вызывает `session.rollback()`, успех — единый `session.commit()` (`ADR 0009`).
- **Единый порядок блокировок (исключение дедлока `1213`):**
  - В `POST /users`: сначала `INSERT INTO users` (захватывает `users.PRIMARY(new_user)` → `users.uq_users_email` → `users.uq_users_nickname`), затем `INSERT INTO user_nicknames` (захватывает `user_nicknames.PRIMARY(nick)`).
  - В `PATCH /users/me`: `require_auth(session, lock_user=True)` захватывает `FOR UPDATE` на `users.PRIMARY(caller)`, затем `UPDATE users` захватывает `users.uq_users_nickname(new_nick)`, затем `INSERT INTO user_nicknames` захватывает `user_nicknames.PRIMARY(new_nick)`.
  - Оба пути захватывают `users.uq_users_nickname(nick)` **строго раньше** `user_nicknames.PRIMARY(nick)`. Строки `users.PRIMARY` у разных пользователей не пересекаются; у одного пользователя два `PATCH /users/me` сериализуются на `users.PRIMARY(caller)` (первый меняет ник и ставит `nickname_change_available_at`, второй после пробуждения под `READ COMMITTED` видит новый таймер и возвращает `429`).
- **Сценарий гонки с чужим прошлым ником:**
  - Если `alice` меняет `"Alpha"` → `"Beta"`, строка `("Alpha", "alice")` уже закоммичена в `user_nicknames` и никогда не удаляется. Даже если `bob` в ту же миллисекунду пытается занять `"Alpha"` в `POST /users` или `PATCH /users/me` и проходит мимо освободившегося `users.uq_users_nickname`, его `INSERT INTO user_nicknames("Alpha", "bob")` гарантированно упирается в `1062` на `user_nicknames.PRIMARY("Alpha")` и откатывает всю транзакцию с `409`.
- **Почему `user_name_history` остаётся до `UPDATE users`:** сохраняется атомарность и существующий e2e-тест `test_users_me_patch_failed_write_keeps_profile` (сбой триггера на `UPDATE users` откатывает `user_name_history`), а PK `(username, old_name)` изолирован по `username` текущего пользователя и не создаёт перекрёстных блокировок.
- **Атомарность последней записи (`ADR 0009`, `tests/routes/test_atomicity.py`):**
  - `POST /users` становится операцией с 2 записями (`INSERT INTO users` → `INSERT INTO user_nicknames`), поэтому добавляется e2e-тест атомарности с `fail_write("INSERT", "user_nicknames")`, проверяющий полный откат `users` (`read_all_rows() == before`); при синке обновляется список методов в `decisions/0009-api-atomicity.md`.
  - Для `PATCH /users/me` новой последней записью при смене на новый ник становится `INSERT INTO user_nicknames`, поэтому в `tests/routes/test_atomicity.py` добавляется сценарий с `fail_write("INSERT", "user_nicknames")`, проверяющий полный откат `users` и `user_name_history` (`read_all_rows() == before`).

## 3. Обработка ошибок

| Условие | `ErrorType` | HTTP | `detail` / `pointer` / заголовки |
|---|---|---|---|
| `nickname` с ведущим/хвостовым пробельным или невидимым символом | `InvalidParameters` | 422 | `pointer: "/nickname"`, `detail: "must not have leading or trailing whitespace"` |
| `POST /users`: `username` занят (обычно или гонка) | `Conflict` | 409 | `"User with username <username> already exists"` |
| `POST /users`: `email` занят (обычно или гонка) | `Conflict` | 409 | `"User with email <email> already exists"` |
| `POST /users`: `nickname` занят (текущий/прошлый/удалённый, обычно или гонка) | `Conflict` | 409 | `"User with nickname <nickname> already exists"` |
| `POST /users`: гонка `1062` с нераспознанным ключом БД | проброс `IntegrityError` → `UnexpectedError` | 500 | `"Unexpected error"` (без тихого фолбэка) |
| `PATCH /users/me`: попытка сменить `nickname` на другой при активном 7-дневном ограничении (приоритет выше `409`) | `TooManyRequests` | 429 | `"Nickname can only be changed once every 7 days"`, заголовок `Retry-After: <секунды >= 1>` |
| `PATCH /users/me`: `nickname` занят другим пользователем (текущий/прошлый/удалённый, обычно или гонка) | `Conflict` | 409 | `"User with nickname <nickname> already exists"` |

## 4. Производительность и объём чтения

- `update_nickname` сохраняет ровно **1 `SELECT` к `users`** (совмещая загрузку `User` и проверку `utf8mb4_0900_ai_ci`-эквивалентности `(User.nickname == nickname)`), что полностью соответствует существующему тесту `src/tests/test_query_efficiency.py`.
- `get_scalar_fields` читает `nickname_change_available_at` в том же одиночном `SELECT` к `users` (без дополнительных запросов).
- Проверка `user_nicknames` идёт точечным поиском по `PRIMARY KEY (nickname)` (`O(1)`).

## 5. Рассмотренные альтернативы

- **Выбранный подход (отдельная таблица `user_nicknames` + `UNIQUE` на `users.nickname` + сохранение `user_name_history`):**
  - Гарантирует вечное закрепление текущих и прошлых ников силами самой MySQL даже в миллисекундных гонках, не ломая семантику `user_name_history` (`name_history` по-прежнему не содержит стартовый ник до его смены).
- **Отвергнутые альтернативы:**
  - *Ставить `UNIQUE` только на `user_name_history.old_name` без `user_nicknames`:* не защищает от гонки между `POST /users` и `PATCH /users/me`, когда ник покидает `users.nickname` и попадает в `user_name_history`.
  - *Заменить `user_name_history` таблицей `user_nicknames` целиком:* меняет семантику `name_history` (стартовый ник попал бы в историю до смены) и ломает существующие тесты `user_name_history`.
  - *Хранить `nickname_changed_at` вместо `nickname_change_available_at`:* при изменении `nickname_change_cooldown_ms` задним числом менялась бы уже показанная пользователю дата разблокировки; кроме того, прямое хранение `nickname_change_available_at` совпадает по имени с полем API и `GET /users/me`.

## 6. Влияние на клиента, `openapi.json` и существующие тесты

- **`server/openapi.json` (`breaking`):**
  - `UsersPostRequest.nickname` и `UsersMePatchRequest.nickname` получают `x-no-edge-whitespace: true`.
  - `GET /users/me`: добавлено значение `nickname_change_available_at` в `requested_data` и nullable-поле `nickname_change_available_at` (`int | null`) в `UserMeDataResponse`.
  - `PATCH /users/me`: добавлены ответы `409` (`ProblemDetails`) и `429` (`ProblemDetails` + заголовок `Retry-After`).
- **Для `client/`:**
  - Перед отправкой `nickname` обрезать крайние пробелы (или показывать ошибку валидации `422`).
  - В настройках профиля запрашивать `nickname_change_available_at` из `GET /users/me` и при не-`null` значении показывать дату следующей доступной смены ника (оставляя доступным редактирование аватара, описания и регистра текущего ника).
  - Обрабатывать `409 /errors/conflict` и `429 /errors/too-many-requests` (с `Retry-After`) на `PATCH /users/me`.
- **Затронутые существующие тестовые файлы (7 файлов, требуют согласования `ALLOW_TEST_CHANGES_PATHS` из-за смены продуктового контракта):**
  1. `src/db/tests/test_user.py`: `test_add_user_lost_race` (точный текст ошибки вместо `"Username or email is already taken"`) и `test_update_nickname_history` (сдвиг `nickname_change_available_at` между сменами ника из-за 7-дневного таймера).
  2. `src/api/tests/test_api_errors.py`: `test_error_type_table` (добавляется `ErrorType.TooManyRequests` в `expected_map`).
  3. `src/api/tests/test_shared.py`: `test_list_fields_max_items_limits` (`maxItems=12` вместо `11` для `UsersMeGetQuery.requested_data`).
  4. `tests/test_helpers_contract.py`: `test_helpers_extract_no_edge_whitespace_only_where_declared` и `test_helpers_build_exact_edge_whitespace_scenarios_from_openapi` (`POST /users` `nickname` теперь объявляет `x-no-edge-whitespace: true`).
  5. `tests/helpers.py`: `ERROR_CODES` (добавляется `"too-many-requests": 429` для `assert_error`).
  6. `tests/routes/test_users_me.py`: `test_users_me_patch` (сдвиг `nickname_change_available_at` перед возвратом к прежнему нику с проверкой 7-дневного ограничения).
  7. `tests/routes/test_concurrency.py`: `test_users_post_vs_change_email_same_email` (точный текст `"User with email ... already exists"` вместо общего) и `test_profile_patch_concurrent_nickname_history` (при 7-дневном ограничении второй параллельный `PATCH /users/me` одного пользователя получает `429`, а не `204`).
- **Защищённый файл, согласованный пользователем в рамках задачи (`ALLOW_PROTECTED_PATHS`):**
  - `.agents/skills/plan-change/SKILL.md` (обновлены правила `grill` — user-first подход).
