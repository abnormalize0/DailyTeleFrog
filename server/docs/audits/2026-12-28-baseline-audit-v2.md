# Baseline Audit сервера (`server/`, `v2`)

**Вердикт:** **BLOCKED** перед переходом к продуктовым фичам ядра платформы ([0175](../../changes/0175-email-verification/proposal.md), [0176](../../changes/0176-account-restoration/proposal.md), [0177](../../changes/0177-admin-and-owner-roles/proposal.md)).

**Точный список препятствий (блокеры):**
1. **`AUD-20261228-dffae52-001` (`P1`, `E1`, `A03.2` / `A11.1`)** — `Transfer-Encoding: chunked` с телом `> 2 МиБ` молча обрезается в `werkzeug 3.1.9` (`LimitedStream.readall()`) и обходит `413 Request Entity Too Large` (`REQ-SYS-004`). На живом Gunicorn `27.0.1` `POST /articles` с валидным JSON + пробелы `2 МиБ + 100 Б` возвращает **`201 Created`** и сохраняет статью в MySQL, а JSON-строка `2 МиБ + 112 Б` — **`400 Bad Request`** вместо `413`.
2. **`AUD-20261228-dffae52-002` (`P1`, `E1`, `A12.3` / `A13.1`)** — фикстуры `in_process_server` и `server` ([tests/conftest.py](../../tests/conftest.py#L353-L373)) очищают тестовую БД только **до** `yield`, оставляя закоммиченные строки и триггеры (`fail_write`, `test_nickname_rules.py:495`) для последующих DB-only тестов на `session`. В `Makefile:154` (`make mutate-e2e`) `tests/spec` стоит перед `tests/infra`, из-за чего документированная команда `make mutate-e2e` (вплоть до примера `TARGET="app.api.routes.articles.*"` из справки `Makefile:146`) падает на `clean tests` в `test_query_efficiency.py` (`AssertionError: assert 5 == 1`).
3. **Незакрытый остаток гипотез `E3` (`E3-1`–`E3-3`)** — из-за `AUD-20261228-dffae52-002` (и длительности `make mutate-e2e`) `352` мутанта из `no tests` Прогона 1 и `247` core-only выживших остались непроверенными в e2e-прогоне `mutmut` (разблокируется после починки `002`).

Блокеров уровня `P0` нет (**`P0 = 0`**). Вся доменная логика, авторизация, матрица доступа, атомарность, конкурентность контура Auth, схема MySQL `8.4.13`, планы `EXPLAIN ANALYZE`, чтение/сериализация `body`/`article_preview` и инфраструктура Docker/деплоя — **полностью зелёные** (`41 / 48` пунктов `PASS`). Помимо двух `P1`, выявлено **5 обязательных нарушений `P2`** (включая 2 реальных пробела силы тестов, найденных именно первым боевым запуском `mutmut`).

---

## 1. Шапка проверки

- **Режим:** `baseline` (полный сходящийся аудит всех 48 пунктов программы `v2`; `STRICT READ-ONLY` — код, тесты, `specs/`, ADR, `changes/` и `ROADMAP.md` не изменялись).
- **Дата:** `2026-12-28`
- **Версия программы:** `v2` ([audit-methodology.md](../audit-methodology.md), [audit-checklist.md](../audit-checklist.md), 48 пунктов).
- **Цель следующего этапа:** переход к продуктовым фичам ядра платформы (`0175` подтверждение email, `0176` восстановление мягко удалённого аккаунта, `0177` роли администратора и владельца сайта).
- **SHA проверяемого состояния:** `dffae52708d46ed0cabb92069917ae33306339c7` (`main`, short SHA `dffae52`).
- **Незакоммиченные и неотслеживаемые изменения:** до старта и после завершения аудита `git rev-parse HEAD` = `dffae52708d46ed0cabb92069917ae33306339c7`, `git status --short` — пусто (до записи текущего отчёта).
- **Окружение:** Linux, Python `3.12.3` (`.venv` и `server-test`), Docker, MySQL `8.4.13` (`InnoDB`, `ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION`, `utf8mb4_0900_ai_ci`, клиентский уровень `READ COMMITTED`), Flask `3.1.3`, Werkzeug `3.1.9`, Pydantic `2.14.4`, Gunicorn `27.0.1`, `pytest 9.2.0`, `coverage 7.18.1`, `mutmut 3.10`.
- **Независимость поиска:** выполнены 6 независимых read-only проходов субагентами (`TypeName: "research"`) с чистым контекстом без доступа к прошлым отчётам (`docs/audits/`), `docs/REJECT_LOG.md` и `changes/`:
  1. `API` (`A02`, `A03`, `A11`) — `pro`;
  2. `Безопасность` (`A04`–`A07`) — `pro`;
  3. `БД` (`A08`–`A10`) — `pro`;
  4. `Архитектура` (`A01`, `A15`) — `pro`;
  5. `Тестирование` (`A12`, `A13`, включая разбор всех отчётов `coverage` и `mutmut`) — `pro`;
  6. `Инфраструктура и документация` (`A14`, `A16`, включая проверку spec drift `specs/*.md`) — `flash`.
- **Выполненные команды и живые проверки координатора:**
  - `make audit-prep` → `quality/.cache/audit_snapshot.md` (`0` нарушений `C901 > 15`, `vulture`, `import-linter`, дублей AST).
  - `make verify` → **PASS** за **`59s`** (`GUARD PASSED`, `90 passed in 58.73s`, `QUALITY GATE PASSED`: `black`, `ruff`, `mypy --strict`, `import-linter`, `vulture`, циклы, тесты маршрутов).
  - `make test-cov` → **PASS** за **`10m 33s`** (`67 passed in 35.84s` unit `app/` + `273 passed in 618.53s` защищённые категории `tests/`; `COVERAGE GATE PASSED`: Tier 1 `97.36%` ≥ 95%, Tier 2 `90.53%` ≥ 85%, Tier 3 `96.14%` ≥ 70%, Overall `94.02%` ≥ 90%; сохранён в `quality/.cache/coverage_report.txt`).
  - **Первый реальный боевой запуск `mutmut 3.10`** в `server-test` (подробный хронометраж и разбор — см. [§3](#3-первый-реальный-боевой-запуск-mutmut-хронометраж-и-разбор)):
    - Прогон 1 (`make mutate` по всему `source_paths` на 67 unit-тестах `app/`): **`5m 49s`**, `5 894` мутанта (`4 975` killed, `4` timeout, `254` survived, `661` no tests);
    - Прогон 2 (`make mutate-e2e TARGET="app.api.*"`, `--max-children 1` на 199 не-гоночных тестах `tests/{spec,infra,quality}`): за **`~62m`** пройдено `467 / 1 683` мутантов (`~9.6 с/мутант`; остановлен с сохранением кэша `mutants_e2e` после замера реальной скорости);
    - Точечный `mutmut-e2e` по 10 мутантам ядра `app.db` (`3 survived` + `7 no tests` из Прогона 1): **`2m 41s`** (`8` killed, `2` эквивалентных survived);
    - Попытка точечного `mutmut-e2e` на оставшихся мутантах `app.api.routes.articles.*` / `app.backend.*`: вскрыла `E1` дефект изоляции БД (`AUD-20261228-dffae52-002`).
  - Живые `E1`-проверки MySQL `8.4.13` (`server-test`): `SELECT @@version, @@sql_mode, @@collation_*`, `information_schema.COLUMNS` и `CHECK_CONSTRAINTS` (`A08.2`); прогретая фикстура (`2 000` статей, `1 000` комментариев, `5 000` реакций, `ANALYZE TABLE`) + `EXPLAIN` и `EXPLAIN ANALYZE` по всем 7 группам запросов (`A10.2`); проверка длинных строк `1 200` символов в `WHERE IN` (`A03.2`).
  - Живое `E1`-воспроизведение `Transfer-Encoding: chunked` (`2 МиБ + 100 Б`) против реального Gunicorn `27.0.1` в `server-test` (`A03.2` / `A11.1`).
  - Живое `E1`-воспроизведение протечки БД между категориями: `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` (`A12.3`).
  - Живые изолированные Docker-проверки (`A14.1`, `A14.2`, **`1m 11s`**, отдельный контур `audit-v2-*`): сборка с кастомным `OS_IMAGE=os_server:audit-v2`, проверка `prod`-образа (`uid=999(appuser)`, 0 тестов/`start.py`/`.env`/`pytest`/`requests`), `make run`, `200 /health`, `docker inspect` ролей `scoped_env.py`, идемпотентный повторный `make init-db`, сбой сборки `make restart-server` (старый контейнер остался `Up` и `200 /health`), штатный `make restart-server`, `make stop` + сохранение `DB_VOLUME` + `make run` + `200 /auth/login`, `503 /health` без утечки DSN при остановленной БД; все временные `audit-v2-*` ресурсы полностью удалены.
- **Ограничения:** `make build-os` не пересобирался с нуля из внешней сети (использован локальный тег `os_server:audit-v2` от `os_server:1.0` для E1-проверки `ARG OS_IMAGE` в `build-code`); полный прогон `make mutate-e2e` по оставшимся `352` мутантам `no tests` и `247` core-only `survived` заблокирован дефектом `AUD-20261228-dffae52-002` и вынесен в `E3`.

---

## 2. Матрица покрытия (все 48 пунктов программы `v2`)

| ID | Объект и охват | Статус | Доказательство / ссылка на находку |
|---|---|---|---|
| **A01.1** | Все 72 prod-модуля `app/` + `start.py`, граф AST/`grimp`, 7 контрактов `import-linter` (`pyproject.toml:80-183`), `cycle_check.py` | **FAIL** | В текущем коде **0** нарушений слоёв и **0** циклов, но контракты `import-linter` не покрывают 14 из 72 модулей (`app.api.schemas*`, `validation`, `openapi`, `shared`) и не запрещают `werkzeug`/`flask_cors`/`pydantic` в `db`/`backend` → [`AUD-20261228-dffae52-006`](#aud-20261228-dffae52-006) (`P2`) |
| **A01.2** | Все 27 файлов `app/api/routes/*.py` (39 обработчиков `api_*`) | **PASS** | AST-скан: `session` используется только для `commit`/`rollback` и передачи в `backend`/`db`; **0** импортов `app.db.scheme` или `sqlalchemy` и **0** прямых `.query`/`.execute` |
| **A01.3** | Все 39 `api_*` маршрутов, `app/backend.py`, `app/db/*.py`, `app/api/shared.py` | **PASS** | Единый порядок декораторов `@app.route → @log_request → @log.timer → @safe_api` (39/39); все 6 мутаций Auth/профиля берут `require_auth(session, lock_user=True)`; прямые вызовы `db.*` (13 файлов) — одиночный CRUD без обхода инвариантов (ADR `0019` §1.1) |
| **A02.1** | 39/39 маршрутов Flask, 39/39 `app/api/registry.py`, 39/39 `openapi.json` | **PASS** | Симметричная разность множеств пуста (`39 == 39 == 39`), `openapi.json == render_openapi_json()` побайтно, `0` неиспользуемых схем и битых `$ref` (`test_openapi_contract.py` PASS) |
| **A02.2** | 39/39 операций: методы, статусы, `Location`, `Retry-After`, тело, идемпотентность, докстринги | **PASS** | `201`+`Location` (`POST /articles`, `/comments`), `429`+`Retry-After` (`PATCH /users/me`), `exclude_unset=True` без `exclude_none`, `413` на всех `requestBody`, все 4 секции докстринга на 39/39 маршрутах (`make verify` + `make test-cov` PASS) |
| **A02.3** | Problem Details (RFC 9457), fail-closed CORS (`parse_cors_origins`, `configure_cors`), `OPTIONS` preflight (25 маршрутов) | **PASS** | `app/api/errors.py`, `app/api/shared.py`: `application/problem+json`, `allow_nan=False`, `405` с `Allow`, fail-closed при пустом `CORS_ORIGINS`, `OPTIONS` → `200`, `b""`, `ACAO`/`ACAM`/`ACAH` (`test_cors_contract.py`, `test_openapi.py` PASS) |
| **A03.1** | 12/12 таблиц `app/db/scheme/` vs `app/api/schemas/`, `_Int32Converter`, `decode_cursor` | **PASS** | Все 11 пар строковых колонок совпадают через `_col_length`/общие константы; `body` (≤ 786 КБ) ≪ `MEDIUMTEXT`, `article_preview` (≤ 20.5 КБ) < `TEXT`, `INT32`/`INT64` границы проверены (`test_input_validation.py` PASS) |
| **A03.2** | Unicode, NUL, суррогаты, JSON, `NaN`/`Infinity`, глубина `> 64`, строгие ASCII-числа, лимит `MAX_CONTENT_LENGTH` (`2 МиБ`) | **FAIL** | NUL/суррогаты/глубина/числа/`Content-Length > 2 МиБ` и длинные строки `1 200` символов в MySQL (`E1`: `404`/`0` без `DataError`) корректны, **но** chunked-тело `> 2 МиБ` молча обрезается в `werkzeug 3.1.9` (`POST /articles` → `201 Created`) → [`AUD-20261228-dffae52-001`](#aud-20261228-dffae52-001) (**`P1`**) |
| **A03.3** | Обязательность, повторы query, `extra="forbid"`, запрет `null`, лимиты списков, RFC 6901 pointer, приоритет `422 > 401 > 404` (39/39) | **PASS** | `app/api/schemas/base.py:259-378`, `app/api/validation.py:130-466`: `strict=True`, `extra="forbid"`, XOR `username`/`email` (`oneOf`), `/field/idx`, валидация стоит до `require_auth`/`optional_auth` на 39/39 маршрутах |
| **A04.1** | Выпуск, хранение, TTL, ротация и разделение `access_tokens` / `refresh_tokens` | **PASS** | `secrets.token_hex(32)` + SHA-256 (`app/db/auth.py:21-93`), TTL `1 ч`/`30 д`, ротация под `rows.lock_user`, разделение таблиц. Отложенные reuse detection / rate limiting / фоновая очистка — `ACCEPTED` по ADR `0012` |
| **A04.2** | `logout`, `logout-all`, `PUT /users/me/password`, `PUT /users/me/email`, `DELETE /users/me`, `PATCH /users/me` (6/6) | **PASS** | Все 6 держат `require_auth(session, lock_user=True)` (`FOR UPDATE` + скалярная перепроверка токена); `logout` проверяет владельца refresh без фильтра `expires_at` (`403` на чужой). Контентные записи без `FOR SHARE` — `ACCEPTED` по ADR `0019` §1.1.1 |
| **A04.3** | `none` (5), `optional` (6), `required` (28) — все 39 операций | **PASS** | Строгий `"Bearer "` (`app/api/shared.py:225-269`); `optional_auth` при пустом/битом/просроченном/отозванном токене возвращает `401`, без отката к гостю; негативные auth-тесты на всех 34 защищённых/опциональных маршрутах |
| **A05.1** | Матрица ролей ADR `0019` §2 по всем 39 операциям | **PASS** | Гость, залогиненный, владелец/автор и игнор-лист (ЧС перекрывает подписки и `include_*`, но не прямой `GET /articles/{id}` и комментарии) полностью соответствуют `specs/*.md`. Платный подписчик, соавтор, бан от автора, роли сообществ/админ — `not-started` по ADR `0013`–`0017` |
| **A05.2** | Владелец, чужой ресурс и мягко удалённые `users`, `articles`, `comments` (39/39) | **PASS** | `DELETE /articles/{id}` — только автор; `DELETE /comments/{id}` — только автор статьи (самоудаление запрещено по ADR `0016`/`0019`); запрет self-reaction и self-relation (`403`); удалённые сущности скрыты/заглушены без утечек; `username`/`email`/все прошлые `nickname` заняты навсегда (`409`) |
| **A05.3** | Все response-модели (`extra="forbid"`), `author_preview`, логирование, `POST /auth/login` | **PASS** | `User.password` `deferred=True`; `author_preview` для удалённого — строго `{"is_deleted": true}`; приватные поля только в `GET /users/me`; timing equalization PBKDF2 в `login`; в логах нет `Authorization`, значений тела, `detail` и `errors` (ADR `0030`) |
| **A06.1** | Все 9 составных операций записи и границы `commit`/`rollback` | **PASS** | `READ COMMITTED` (`app/api/shared.py:208`); `commit`/`rollback` исключительно в `app/api/routes/*.py`, в `backend`/`db` только `flush` и savepoint `add_if_missing` (`test_transactions.py` PASS) |
| **A06.2** | Откат при отказе каждого шага всех 9 составных операций и 4 UPSERT реакций | **PASS** | Полное покрытие реальными MySQL-триггерами `fail_write` со сравнением `read_all_rows() == before` в `tests/security/e2e/test_atomicity.py` и `test_nickname_rules.py:303-339` (PASS в `make test-cov`) |
| **A06.3** | Сопоставление HTTP-ответа и состояния БД после ошибки (39/39) | **PASS** | `500 /errors/internal-error` с откатом всех строк при сбое записи; `403`/`409`/`422`/`429` явно откатывают транзакцию; `extract_duplicate_key_name` использует заякоренный regex `$` (`app/db/rows.py:19`) |
| **A07.1** | Блокировки (`FOR UPDATE`/`FOR SHARE`, FK) и перепроверка доступа для 9 мутаций Auth/аккаунта | **PASS** | Единый порядок блокировок `users.PK` → `access_tokens` → `refresh_tokens`, и `users.uq_users_nickname` → `user_nicknames.PRIMARY`; `authenticate(email)` перепроверяет email и `is_deleted` под `FOR SHARE` по `PK` (`app/db/user.py:322-357`) |
| **A07.2** | Оба порядка пересечений контура Auth/аккаунта, запрет потерянных обновлений и дедлоков `1213` | **PASS** | Сериализация по `users.PK` исключает потерянные обновления `nickname`/`name_history` и дедлоки `1213` внутри контура Auth; межпользовательские гонки по `username`/`email`/`nickname` разрешаются `1062 → 409` |
| **A07.3** | Реальность пересечения в `test_concurrency.py`, `tests/security/db/`, `test_nickname_rules.py` и границы ADR `0019` §1.1 | **PASS** | Реальное пересечение через MySQL `GET_LOCK` + `information_schema.processlist` и `threading.Barrier(8)` поверх Gunicorn (`make test-cov` PASS); границы контентных гонок и встречного `PUT /users/{u}/subscription` — `ACCEPTED` по ADR `0019` §1.1 |
| **A08.1** | 12/12 ORM-таблиц `app/db/scheme/`: PK, FK, `ondelete`, `UNIQUE`, `CHECK`, `NULL`, `server_default` | **PASS** | Все 12 таблиц соответствуют `ARCH_INVARIANTS.md` и ADR `0002`/`0005`/`0021`/`0026`/`0032`/`0034`; `CHECK` на `utf8mb4_0900_bin` во всех 4 таблицах реакций/связей |
| **A08.2** | Collation, диапазоны типов, `server_default`, `sql_mode` (живой `E1` в MySQL `8.4.13`) | **PASS** | `E1` в `db-test`: `MySQL 8.4.13`, `InnoDB`, strict `sql_mode`, `utf8mb4_0900_ai_ci` для всех идентификаторов, `utf8mb4_0900_bin` + `CHECK` для всех 4 колонок `reaction_type`/`relation_type`, `is_deleted NOT NULL DEFAULT 0` |
| **A08.3** | Все индексы 12 таблиц vs условия `WHERE`, `JOIN`, `GROUP BY`, `ORDER BY` и FK в `app/db/*.py` | **PASS** | Все FK покрыты; составные `ix_articles_author_username_is_deleted_creation_date_id`, `ix_comments_author_username_is_deleted_article_id`, `ix_articles_is_deleted_creation_date_id`, `ix_comments_article_id_creation_date_id`, `ix_article_tags_article_id` соответствуют запросам |
| **A09.1** | Взаимоисключение реакций и связей при записи (`UPSERT`), снятии и чтении во всех проекциях | **PASS** | Атомарный `ON DUPLICATE KEY UPDATE`, точечный `DELETE`, единый MVCC `SELECT` с SQL-классификацией (`test_reactions.py`, `test_consistent_reads.py`, `test_canonical_enum_types.py` PASS) |
| **A09.2** | Мягкое удаление (`users`/`articles`/`comments`), итеративное дерево комментариев (`rating`/`newest`), `user_nicknames` + 7-дн. cooldown | **PASS** | Заглушки, итеративная сборка/подсчёт/сериализация дерева (`O(N log N)`), приоритет `429 > 409`, `retry_after >= 1`, смена регистра/диакритики не запускает таймер, точный повтор — no-op |
| **A09.3** | `user.get_rating`, счётчики, 3 ленты (`popular`/`new`/`personal`), фильтры, keyset-курсор vs `specs/*.md` | **PASS** | Формула рейтинга, `period` (`day`/`week`/`month`/`year`/`all`) с фиксацией `window_start` в курсоре, `OR` подписок с приоритетом ЧС, `AND` `include_tags`, кросс-ленточная/кросс-периодная проверка курсора |
| **A10.1** | Счётчики SQL при росте выборки во всех путях чтения | **PASS** | `O(1)` запросов (0 N+1): `feed_get` + `previews_by_ids`, `comment.from_article`, дедупликация `requested_data` (`test_query_efficiency.py` PASS) |
| **A10.2** | Живые `E1` `EXPLAIN` и `EXPLAIN ANALYZE` в MySQL `8.4.13` на 2 000 статей / 1 000 комментариев / 5 000 реакций (7 групп запросов) | **PASS** | `new` + `include_authors=[single]` стр. 1 и глубокая (`0.13`/`0.26 мс`, `Covering index range scan`, `key_len=143`), `date bounds + cursor` (`0.20 мс`), `personal` стр. 1 и глубокая `id=101` (`0.45 мс`, `type=range`, `key_len=13`, без `filesort`), `popular week/all` (`Materialize` 1 раз, `8.5–10.6 мс`), `previews_by_ids` 50 id (`< 1.5 мс`), `comment.from_article` (`1.81 мс`), `user.get_rating` (`Using index` на обеих таблицах, `0.91 + 1.53 мс`) |
| **A10.3** | Чтение `body`/`article_preview`/`password`, сериализация и пиковая память | **PASS** | `body` не читается в лентах/метаданных; `password` `deferred=True`; однократная сериализация при записи + вставка сырых UTF-8 чанков `256 КБ` через `pydantic_core` на чтении (`test_article_serialization.py`: `0` `json.loads`/`dumps`, ≤ 50 мс, ≤ 3× RAM — PASS) |
| **A11.1** | Трассировка исключений до HTTP-ответа (`decorators.py`, `errors.py`, `shared.py`, `validation.py`) | **FAIL** | Цепочка `safe_api → handle_http_exception` работает для `404`/`405`/`500` и `Content-Length > 2 МиБ`, **но** на chunked `> 2 МиБ` `RequestEntityTooLarge` никогда не возникает (а `test_decorators.py:187-198` подменяет его ручным `raise`) → [`AUD-20261228-dffae52-001`](#aud-20261228-dffae52-001) (**`P1`**) |
| **A11.2** | Все 9 `except` в `app/db/`: `IntegrityError` (`1062`), `OperationalError`, `DataError`, `SQLAlchemyError` | **PASS** | Только `1062` (с заякоренным именем ключа в `add_user`/`update_nickname`) переводится в `409`/`422`; прочие `IntegrityError`/`OperationalError`/`DataError` пробрасываются в `500`; `db/health.py` → `503` |
| **A11.3** | Тихие отказы, ложный успех и отсутствие секретов/PII/`detail`/`errors` в логах (ADR `0030`) | **PASS** | `0` тихих фолбэков вместо `Status.error`; в логах `log_request` отсутствуют `Authorization`, значения тела, `detail` и `errors` (`test_logging.py` PASS) |
| **A12.1** | 50/50 `REQ-ID` из `specs/*.md`, 39/39 парных e2e-тестов `api_*`, 0 моков и `skip`/`xfail` во всех 5 категориях | **PASS** | 39/39 `api_*` имеют парные `test_*` в `tests/spec/routes/`; все 50 `REQ-ID` покрыты тестами; `0` запрещённых моков и `skip`/`xfail`; `make test-cov` (`67` unit + `273` tests) PASS |
| **A12.2** | Сила критических `assert`: разбор всех 324 выживших мутантов из `mutmut_core.txt` и `mutmut_e2e.txt` по Admissibility Gate | **FAIL** | Подтверждены 2 реальных пробела тестов: `_count_unescaped_quotes` (8 мутантов → голый `NaN`/`Infinity`) и равенство границ `lower_rating == upper_rating` / `lower_date == upper_date` → [`AUD-20261228-dffae52-003`](#aud-20261228-dffae52-003), [`AUD-20261228-dffae52-004`](#aud-20261228-dffae52-004) (оба `P2`). *Непроверенная часть:* `352` `no tests` и `247` core-only `survived` не прогнаны в e2e из-за `AUD-20261228-dffae52-002` (см. [§3](#3-первый-реальный-боевой-запуск-mutmut-хронометраж-и-разбор) и [§6](#6-гипотезы-e3)). |
| **A12.3** | Изоляция глобального состояния, `shared._engine`, CORS, `event.listen`, потоков, `in_process_server`, `server`, `fail_write` | **FAIL** | `shared._engine`, CORS, логгер и `event.listen` изолированы корректно, **но** `in_process_server`, `server`, `fail_write` и `test_nickname_rules.py:495` не очищают БД/триггеры в teardown, ломая `test_query_efficiency.py` и `make mutate-e2e` → [`AUD-20261228-dffae52-002`](#aud-20261228-dffae52-002) (**`P1`**) |
| **A13.1** | Цели `verify.sh`, `quality_gate.py`, `mypy tests`, `vulture`, `check_coverage.py`, `pyproject.toml`, `Makefile` (`mutmut`) | **FAIL** | `black`/`ruff`/`mypy --strict` (вкл. `tests/` и `quality/`)/`vulture` (без `tests/`)/циклы/маршруты — PASS, **но**: (1) `make mutate-e2e` сломан из-за [`AUD-20261228-dffae52-002`](#aud-20261228-dffae52-002) (**`P1`**); (2) конфликт `source`+`include` в `pyproject.toml:207-208` исключает `start.py` из `make test-cov` (`Tier 3: files=6` вместо `7`) → [`AUD-20261228-dffae52-005`](#aud-20261228-dffae52-005) (`P2`) |
| **A13.2** | `guard.py`, `guard_checks.py`, `spec_guard.py`, `review_gate.py`, 5 категорий, `approved.sha256` / `approved_tests.json` / `approved_protected.json`, запрет подавлений | **PASS** | Все манифесты валидируются строго из `HEAD`; старые env/CLI обходы удалены и падают fail-closed; запрет `skip`/моков/подавлений работает во всех 5 категориях (`quality/tests/test_quality_scripts.py` PASS в `make verify`; границы AST по ADR `0019` §1.1.4 соблюдены) |
| **A13.3** | `guard_git.py`, `guard.py`, `spec_guard.py`: diff из `server/`, `--base` (вкл. staged-only), untracked и не-ASCII пути | **PASS** | `collect_diff_cmds` проверяет `--cached <ref>` и `<ref>`, `run_git` задаёт `-c core.quotepath=false`, `compute_diff_fingerprint` хеширует staged + worktree + untracked (`make verify` 90/90 PASS) |
| **A14.1** | Сборка (`OS_IMAGE`), `make run`, `init-db`, `/health`, `wsgi.py`, `start.py` (живой `E1` в изолированном Docker) | **PASS** | `E1` в контуре `audit-v2-*`: `build-code` с `OS_IMAGE=os_server:audit-v2`, `make run`, `200 {"status":"ok"}`, повторный `make init-db` (`exit 0`), `503 /errors/service-unavailable` без DSN при остановке БД |
| **A14.2** | Перезапуск, сбой сборки `restart-server`, сохранность данных при `stop` + `run` (живой `E1` в Docker) | **PASS** | `E1`: при битом `OS_IMAGE` `restart-server` падает на сборке, прежний `audit-v2-server` сохраняет `CID` и `200 /health`; штатный `restart-server` обновляет контейнер; `POST /users` переживает `make stop` + `make run` → `200 /auth/login` |
| **A14.3** | Все `deployment/requirements*.txt`, `prod` vs `test` образы, `appuser`, `scoped_env.py` | **PASS** | `E1` + AST: все пакеты запиннены и используются; в `prod` `uid=999(appuser)`, 0 тестов/`start.py`/`.env`/`pytest`/`requests`; `docker inspect` подтверждает строгую изоляцию переменных по ролям (`audit-v2-db`, `audit-v2-server`, `db-test`, `server-test`) |
| **A15.1** | Расходящиеся дубли правил и констант в 72 модулях `app/` + `start.py` | **PASS** | `TAG_NAME_MAX_LENGTH`, `NICKNAME_MAX_LENGTH`, `_col_length`, `INT32`/`INT64`, `enforce_max_content_length` вынесены в единые источники; расходящихся дублей с риском `DataError`/`500` нет (мелкие дубли — в `P3`) |
| **A15.2** | Вызываемость prod-символов `app/` + `start.py` и охват `vulture` без `tests/` | **PASS** | `vulture` сканирует ровно `87` prod-файлов (`0` из `tests/`/`conftest.py`); прямой прогон `vulture --min-confidence 0` без whitelist и AST-проверка подтверждают **0** неиспользуемых prod-символов |
| **A15.3** | Сложность (`C901`) и недостижимые ветви в `app/` + `start.py` | **PASS** | `ruff C901 max-complexity=15`: `0` нарушений; `mypy --warn-unreachable`: `0` ошибок в 89 файлах; защитные ветви и мелкие неточности докстрингов без поломки контракта — в `P3` |
| **A16.1** | Все 30 `accepted` ADR (`decisions/*.md`) с учётом `partial`/`not-started` и `0019` | **PASS** | Исторические правки синхронизированы через `[!NOTE]` и перекрёстные ссылки; технических противоречий в правилах, способных породить баг, не обнаружено (переехавшие пути `src/` → `app/` — `P3`) |
| **A16.2** | Воспроизводимость команд `README.md`, `docs/dev-commands.md`, правила всех 7 скиллов `.agents/skills/*/SKILL.md` | **PASS** | Все документированные команды `Makefile`/Docker/`pytest` (кроме сломанного кодом `make mutate-e2e`, учтённого в `A13.1`/`002`) и правила 7 скиллов технически корректны (одиночная устаревшая ссылка `app/db/tests/test_scheme.py` в `dailytelefrog-db-schema` — `P3`) |
| **A16.3** | Соответствие кода и тестов 5 каноническим `specs/*.md` (`REQ-ID`), согласованность `AGENTS.md`, `ARCH_INVARIANTS.md` и промптов | **FAIL** | 49 из 50 `REQ-ID` и все системные инструкции согласованы, **но** в `specs/system.md:33` (`REQ-SYS-002`) сохранился spec drift: указано `37` операций вместо `39` и требование побайтового совпадения HTTP-тела `GET /openapi.json` с `server/openapi.json` → [`AUD-20261228-dffae52-007`](#aud-20261228-dffae52-007) (`P2`) |

---

## 3. Первый реальный боевой запуск `mutmut`: хронометраж и разбор

Впервые после внедрения `mutmut 3.10` (`#0183`–`#0184`) инструмент запущен в реальном боевом режиме (не на тестовых единичных модулях) в контейнере `server-test`.

### Фактический хронометраж (vs ориентиры `docs/audit-methodology.md`)

| Этап запуска `mutmut` | Команда / объём | Прогноз в `audit-methodology.md` | **Фактическое время** | Итог и скорость |
|---|---|---|---|---|
| **Прогон 1 (ядро + весь `source_paths` на unit-тестах `app/`)** | `make mutate` (`52` файла, **`5 894`** мутанта, 67 unit-тестов параллельно по ядрам CPU) | `~10–15 мин` | **`5m 49s`** (`349 с`, включая `~21 с` генерацию мутантов, `stats` и `clean tests`) | **Быстрее прогноза в ~2×!** `4 975` killed, `4` timeout, `254` survived, `661` no tests. Mutation Score = **`95.14%`** (`4975 / (4975 + 254)`). По ядру (`request_status` + `backend` + `db`) выжили всего **3** мутанта (все в `app.db.article_feed`) и `79` `no tests`. |
| **Прогон 2 (`app.api.*` на e2e/контрактных/инфра-тестах)** | `make mutate-e2e TARGET="app.api.*"` (`1 683` мутанта, 199 не-гоночных тестов `tests/{spec,infra,quality}`, `--max-children 1`) | `~30–60 мин` | **`~62m`** на первые `467 / 1 683` (**`27.7%`**); **экстраполяция полного `app.api.*` ≈ `3.5–4.0 часа`** | **В 4–6× медленнее прогноза!** За `~62m` пройдено `118` мгновенных `no tests` и `349` реальных мутантов (`~9.6 с/мутант` на `articles_item.py`, `text_rules.py`, `validation.py`). Причина: (1) отдельный кэш `mutants_e2e` впустую перепроверяет `756` мутантов `app.api.*`, **уже убитых** в Прогоне 1 за `5m 49s`; (2) каждый выживший мутант прогоняет все 16–70 назначенных e2e-тестов с PBKDF2/`TRUNCATE` (`~30–60 с` на 1 выживший мутант). |
| **Точечный `mutmut-e2e` по ядру `app.db`** | `mutmut run --max-children 1` по `3 survived` (`article_feed`) + `7 no tests` (`article._count_likes`) = `10` мутантов (на прогретом `mutmut-stats.json`) | — | **`2m 41s`** (`175.3 с`, включая `35.6 с` генерацию + `clean tests`) | `0.12 мутанта/сек` (`~8.3 с/мутант`): **`8` killed**, **`2` эквивалентных survived** (`encode_cursor__mutmut_58` `"ASCII"`, `_count_likes__mutmut_5` `query(None).count()`). На всём DB-слое (`> 3 000` мутантов) осталось **0 реальных пробелов**! |
| **Точечный `mutmut-e2e` по остатку `app.api.routes.articles.*` / `app.backend.*`** | `220` оставшихся мутантов `app.db` + `app.backend` + `app.api.routes` | — | Упал на `clean tests` за **`~50–90 с`** | Заблокирован реальным дефектом [`AUD-20261228-dffae52-002`](#aud-20261228-dffae52-002): порядок `tests/spec` → `tests/infra` в `Makefile:154` и отсутствие очистки БД в `finally:` у `in_process_server` роняют `test_query_efficiency.py`. |

**Сводные метрики `mutmut` (Прогон 1 + проверенная часть Прогона 2):**
- Всего мутантов в `[tool.mutmut].source_paths`: **`5 894`**.
- Убито / timeout (`killed + timeout` хотя бы в одном прогоне): **`5 218`**.
- Выжили после проверки в e2e: **`77`** (из них **`8`** — реальный `P2`-дефект `AUD-20261228-dffae52-003` в `app/api/text_rules.py::_count_unescaped_quotes`, остальные **`69`** — эквивалентные / защитные ветви / тексты внутренних ошибок / `P3`).
- Выжили в Прогоне 1 (не дошли до e2e): **`247`** (из них **`2`** — реальный `P2`-дефект `AUD-20261228-dffae52-004` на равенство `lower == upper` в `app/api/schemas/articles.py`).
- `no tests` в Прогоне 1 и не проверены в e2e (заблокированы `002` + лимитом времени): **`352`** (`app.api.routes.articles`: 129, `app.backend`: 72, `app.api.schemas.base`: 33, `app.api.validation.validate_path_text`: 18, `app.api.text_rules._encode_utf8_chunked`: 17, `app.api.shared`: 16, `app.api.schemas.auth`: 8 и др. — вынесено в `E3`).
- Combined Mutation Score по проверенным мутантам: `5218 / (5218 + 77 + 247)` = **`94.15%`**.

**Практический вывод по организации `mutmut-e2e` (рекомендуется учесть при фиксе `AUD-20261228-dffae52-002`):**
1. Для полного `baseline`-аудита `make mutate-e2e` целесообразно запускать **не** по `TARGET="app.api.*"` целиком (`1 683` мутанта ≈ `3.5–4 часа`), а автоматически отбирать только не убитые в Прогоне 1 мутанты из `mutants/**/*.meta` (`survived` + `no tests` — всего `915` штук вместо `1 683 + 82`, экономия `> 2 часов` без потери покрытия).
2. После починки `AUD-20261228-dffae52-002` и уточнения отбора обновить ориентиры времени `make mutate` (`~6 мин`) и `make mutate-e2e` в [docs/audit-methodology.md](../audit-methodology.md).

---

## 4. Сверка с историей и Anti-Drift

### Предыдущий реестр `2026-12-21-full-audit-v1.md` (`0456784`)
Из 22 находок предыдущего полного аудита `v1`:
- **18 находок** (`001`–`008`, `012`–`015`, `017`–`022`) закрыты задачами `#0149`–`#0156`, `#0158`–`#0159`, `#0163`–`#0168` (`0` регрессий, при этом в `#0154` по `006` часть модулей `app.api.*` осталась без контрактов `import-linter` → `INCOMPLETE` `AUD-20261228-dffae52-006`).
- **4 находки** (`009`–`011` недостижимые защитные ветви/докстринги и `016` границы regex `guard.py`) были переведены в `P3` при калибровке методики `v2` (`#0180`) и в текущем аудите повторно не поднимались.
- Функциональные и процессные изменения после `0456784` (`#0169` блочный `body`/превью/лимит 2 МиБ, `#0170`–`#0171` `changes/` и `specs/`, `#0172` уникальность `nickname` + cooldown, `#0173` разделение лент, `#0174` сортировка комментариев, `#0178`–`#0185` гарды, 5 категорий тестов, `coverage.py`, `mutmut`, `approved_protected.json`) проверены полностью.

### Принятые риски (`ACCEPTED`) и отсечения `ANTI-DRIFT`

Следующие наблюдения проверены координатором по [decisions/0019](../../decisions/0019-accepted-risks-and-open-backlog.md), [docs/REJECT_LOG.md](../REJECT_LOG.md) и секции `P3` [2026-12-21-full-audit-v1.md](2026-12-21-full-audit-v1.md) и **отсечены (не допущены в `P0`–`P2`)**:

| № | Кандидат / наблюдение | Статус | Источник основания |
|---|---|---|---|
| 1 | Отсутствие лимита глубины комментариев на сервере, запрет самоудаления комментариев, миллисекундные TOCTOU на контентных записях без `FOR SHARE`, встречный дедлок `PUT /users/{u}/subscription` × `DELETE /users/me`, заморозка самописных AST-чекеров в `quality/` | `ACCEPTED` | [decisions/0019](../../decisions/0019-accepted-risks-and-open-backlog.md) §1, §1.1 |
| 2 | Отложенные reuse detection refresh-токенов, rate limiting, фоновая очистка истёкших токенов, проверка утёкших паролей | `ACCEPTED` | [decisions/0012](../../decisions/0012-account-security.md) |
| 3 | `validate_raw_json_object_bytes` пропускает `1e309`/`1e500` (валидный RFC 8259; на `POST /articles` блокируется) | `ANTI-DRIFT` (`P3`) | [docs/REJECT_LOG.md](../REJECT_LOG.md) (`0149`, принятый `MINOR`) |
| 4 | Отсутствие `Access-Control-Expose-Headers` (`Location`, `Retry-After`) и `Vary: Origin` в CORS | `ANTI-DRIFT` (`P3`) | [2026-12-21-full-audit-v1.md](2026-12-21-full-audit-v1.md) §9 (`P3`) |
| 5 | Неэкранированный `\n` (`%0a`) в `request.path` в plain-text логе `log_request` | `ANTI-DRIFT` (`P3`) | [2026-12-21-full-audit-v1.md](2026-12-21-full-audit-v1.md) §9 (`P3`) |
| 6 | Отсутствие `minItems: 1` у `requested_data` в `openapi.json` (в рантайме закрыто `required: true`) | `ANTI-DRIFT` (`P3`) | [2026-12-21-full-audit-v1.md](2026-12-21-full-audit-v1.md) §9 (`P3`) |
| 7 | `sql_mode` по дефолту MySQL `8.4.13`; `access_tokens`/`refresh_tokens` на `utf8mb4_0900_ai_ci`; `comments_count` без `is_deleted` в индексе; `_validate_input_invariants` `C901 = 15` | `ANTI-DRIFT` (`P3`) | [2026-12-21-full-audit-v1.md](2026-12-21-full-audit-v1.md) §9 (`P3`) |
| 8 | Мелкие нерасходящиеся дубли (`< 10` строк), защитные мёртвые ветви (`_Int32Converter(signed=True)`, `errors.py:46,70`, `Enum`-ветви `base.py`), устаревшие ссылки (`src/` в старых ADR, `app/db/tests/test_scheme.py` в `SKILL.md`) | `ANTI-DRIFT` (`P3`) | Калибровка `v2` ([audit-methodology.md](../audit-methodology.md)) |

*(Примечание по `AUD-20261228-dffae52-001` и Anti-Drift: в `2026-12-21-full-audit-v1.md` упоминалось ограничение Werkzeug `3.1.9` для `chunked` со ссылкой на `0030`, но в `0030:27-28` речь шла о не-JSON потоке без чтения, тогда как для JSON ожидался `RequestEntityTooLarge`. В текущем аудите установлены **два новых триггера**: (1) в `#0171` принят канонический `REQ-SYS-004` (`specs/system.md:69-73`), прямо требующий `413` для chunked `> 2 МиБ`; (2) впервые получено живое `E1` на Gunicorn `27.0.1`, что `LimitedStream.readall()` молча усекает даже `application/json` и пропускает запрос `> 2 МиБ` до `201 Created` с коммитом в БД. Поэтому Anti-Drift правомерно не отсекает `001`.)*

---

## 5. Карточки подтверждённых находок (`P0`–`P2`)

### P1 (блокеры перехода к продуктовым фичам `0175`–`0177`)

#### `AUD-20261228-dffae52-001` — Chunked-тело `> 2 МиБ` молча обрезается в `werkzeug 3.1.9` и обходит `413 Request Entity Too Large` (`REQ-SYS-004`)
- **Пункт программы:** `A03.2`, `A11.1`
- **Приоритет / Доказательность / Происхождение:** **`P1`** / **`E1`** / **`MISSED`** *(+ spec-требование закреплено в `#0171`, `4550638`)*
- **Нарушенный инвариант и основание:** каноническая спецификация [specs/system.md](../../specs/system.md#L69-L73) (`REQ-SYS-004`: *«WHEN поступает запрос на любой маршрут с `Content-Length > 2097152` ... либо chunked-телом свыше `2 МиБ` THEN запрос отклоняется с `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`) до проверки `Content-Type`»*) и [decisions/0030](../../decisions/0030-redact-error-response-logs.md#L27-L28).
- **Объект (путь и строка):** [app/api/errors.py](../../app/api/errors.py#L86-L104) (`enforce_max_content_length`), [app/api/decorators.py](../../app/api/decorators.py#L67-L89) (`_summarize_body`), [app/api/validation.py](../../app/api/validation.py#L301-L308) (`parse_body`), [app/api/text_rules.py](../../app/api/text_rules.py#L339-L342) (`unexpected_body_errors`), [app/api/tests/test_decorators.py](../../app/api/tests/test_decorators.py#L187-L198).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** сервер запущен под Gunicorn `27.0.1` (`app.api.wsgi:create_app(server_mode='test')`, `MAX_CONTENT_LENGTH = 2 * 1024 * 1024 = 2 097 152` байт, `werkzeug==3.1.9`), авторизован пользователь `alice`.
  - **WHEN** клиент отправляет HTTP/1.1 запросы с `Transfer-Encoding: chunked` (без `Content-Length`) и телом `> 2 097 152` байт:
    1. `POST /articles` (`Content-Type: application/json`), тело = валидный JSON статьи + пробелы до `2 097 252` байт (`2 МиБ + 100 Б`);
    2. `POST /articles` (`Content-Type: application/json`), тело = `{"title":"` + `a` × `(2 МиБ + 100)` + `"}` (`2 097 264` байт);
    3. `GET /health` (`Content-Type: text/plain` или `application/json`), тело `2 097 252` байт (проверено прямым WSGI-вызовом).
  - **THEN** по `REQ-SYS-004` сервер обязан вернуть `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`).
- **Наблюдаемый результат (`E1` на живом Gunicorn `27.0.1` в `server-test`):**
  1. `POST /articles` (валидный JSON + пробелы `2 МиБ + 100 Б`) вернул **`201 Created` (`{"article_id": 1}`)** и закоммитил статью в MySQL;
  2. `POST /articles` (строка `2 МиБ + 112 Б`) вернул **`400 Bad Request` (`/errors/bad-request`)** вместо `413`;
  3. `GET /health` (chunked `> 2 МиБ`) вернул **`422 Unprocessable Entity`** вместо `413`.
- **Измеримое инженерное последствие:** нарушение контракта `REQ-SYS-004` на всех маршрутах при `Transfer-Encoding: chunked`: молчаливое усечение входного потока ровно на `2 097 152` байтах без уведомления клиента, ложный `201 Created` при превышении лимита и `400`/`422` вместо `413`. (Память при этом ограничена `2 МиБ` за счёт `LimitedStream`, поэтому `P1`, а не `P0`.)
- **Первопричина:** в `werkzeug 3.1.9` метод `LimitedStream.readall()` прекращает чтение при `_pos == limit` и не делает контрольного чтения `read(1)`, которое вызвало бы `on_exhausted()` → `RequestEntityTooLarge()`. Одновременно `enforce_max_content_length()` проверяет только `request.content_length`, а не фактический поток при `Transfer-Encoding: chunked`.
- **Аналогичные места:** все 8 маршрутов с `parse_body` и все 31 маршрут с `parse_query`/`require_no_params` (`unexpected_body_errors`).
- **Связь с задачами и причина пропуска:** в `app/api/tests/test_decorators.py:187-198` `413` на chunked имитировался искусственным `raise RequestEntityTooLarge()` вместо подачи реального потока `> 2 МиБ`; в `tests/spec/routes/test_logging.py` тестировались только запросы с `Content-Length`.
- **Критерий устранения:** при `Transfer-Encoding: chunked` (отсутствии `Content-Length`) проверять превышение `max_content_length` чтением не более `max_content_length + 1` байт (либо контрольным `read(1)` за границей лимита) и поднимать `RequestEntityTooLarge` (`413`, `type: "about:blank"`) с логированием `Result: 413 Request Entity Too Large` до валидации схемы (и согласовать обработку не-JSON chunked между `REQ-SYS-004` и `decisions/0030`).
- **Детерминированная проверка (храповик):** e2e-тест в `tests/spec/routes/test_logging.py` с реальным `Transfer-Encoding: chunked` (`2 МиБ` = граница, `2 МиБ + 1` валидный JSON + пробелы, `2 МиБ + 1` длинная строка и `GET` с chunked-телом) против WSGI/Gunicorn + unit-тест в `app/api/tests/test_decorators.py` с реальным `BytesIO` и `wsgi.input_terminated=True` вместо ручного `raise`.
- **Решение:** **`FIX NOW`** (задача `#0186`).

#### `AUD-20261228-dffae52-002` — Протечка строк БД и MySQL-триггеров из фикстур `in_process_server` / `server` / `fail_write` ломает DB-only тесты и блокирует `make mutate-e2e`
- **Пункт программы:** `A12.3`, `A13.1`
- **Приоритет / Доказательность / Происхождение:** **`P1`** / **`E1`** / **`INTRODUCED`** *(в `#0181`–`#0184`, коммиты `bab243e`, `f47c078`, `5d5389d`)*
- **Нарушенный инвариант и основание:** межтестовая изоляция БД (`A12.3`) и работоспособность документированной команды `make mutate-e2e` ([Makefile](../../Makefile#L146-L156), [docs/audit-methodology.md](../audit-methodology.md#L99-L107)).
- **Объект (путь и строка):** [tests/conftest.py](../../tests/conftest.py#L353-L373) (`in_process_server`), [tests/conftest.py](../../tests/conftest.py#L455-L520) (`server`), [tests/conftest.py](../../tests/conftest.py#L702-L725) (`fail_write`), [tests/spec/routes/test_nickname_rules.py](../../tests/spec/routes/test_nickname_rules.py#L495) (`CREATE TRIGGER gate_after_update_users`), [Makefile](../../Makefile#L154) (`mutate-e2e`).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** в `in_process_server` (`tests/conftest.py:364`) `_truncate_test_tables(db_engine)` вызывается только до `yield`, а в `finally:` очистка таблиц отсутствует (аналогично `server` вызывает `reset_test_schema` только до `yield`; `fail_write` и `test_nickname_rules.py:495` не делают `DROP TRIGGER` в `finally:`).
  - **WHEN** выполняется либо:
    1. `docker exec -w /app server-test python3 -m pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body -v`, либо
    2. документированная команда `make mutate-e2e TARGET="app.api.routes.articles.*"` (буквальный пример из `Makefile:146`, где `Makefile:154` передаёт `["tests/spec", "tests/infra", "tests/quality", ...]`).
  - **THEN** DB-only тесты `tests/infra/perf/test_query_efficiency.py` обязаны видеть чистую БД и проходить независимо от порядка запуска; `clean tests` в `make mutate-e2e` обязан завершаться с кодом `0`.
- **Наблюдаемый результат (`E1` в `server-test`):**
  1. `test_pages_get_uses_constant_query_count_and_no_body` падает: **`AssertionError: assert 5 == 1`** (видит 4 статьи, оставленные `test_articles_post`);
  2. `mutmut run` по `app.api.routes.articles.*` / `app.backend.*` падает на `clean tests` (`Failed to run clean test`, `AssertionError: assert 2 == 1` в `test_query_efficiency.py:114`).
- **Измеримое инженерное последствие:** полный прогон `make test` / `make test-cov` проходил только за счёт случайного алфавитного порядка каталогов (`tests/infra` < `tests/security` < `tests/spec`); любой неалфавитный запуск и документированный `make mutate-e2e` на модулях лент/бэкенда гарантированно падают, оставив в текущем аудите `352` мутанта из `no tests` без e2e-проверки.
- **Первопричина:** при вынесении `in_process_server` (`#0182`) и `make mutate-e2e` (`#0184`) очистку БД оставили только в setup e2e-фикстур, не учтя DB-only тесты на откатываемой `session`, запускаемые после `tests/spec`.
- **Аналогичные места:** `server` (`tests/conftest.py:455-520`) перед `tests/security/db/*` при обратном порядке; `fail_write` (`tests/conftest.py:721`) и `test_nickname_rules.py:495`.
- **Критерий устранения:** вызывать `_truncate_test_tables(db_engine)` в `finally:` фикстур `in_process_server` и `server` (с `DROP TRIGGER` для всех триггеров схемы в `fail_write` и `test_nickname_rules.py:495`); дополнительно в рамках задачи рекомендуется оптимизировать `make mutate-e2e` для `baseline` (опциональный отбор только не убитых в Прогоне 1 мутантов из `mutants/**/*.meta`) и актуализировать ориентиры времени в [docs/audit-methodology.md](../audit-methodology.md).
- **Детерминированная проверка (храповик):** запуск `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` + `make mutate-e2e TARGET="app.api.routes.articles.x_extract_feed_filters*"` в `server-test` проходят с кодом `0`.
- **Решение:** **`FIX NOW`** (задача `#0187`; после фикса также закрыть `E3-1`–`E3-3`).

---

### P2 (обязательный технический долг; допускает параллельную разработку фич после снятия P1)

#### `AUD-20261228-dffae52-003` — Пробел тестов экранированных слэшей/кавычек в `_count_unescaped_quotes` пропускает голый `NaN`/`Infinity` в HTTP-ответ
- **Пункт программы:** `A12.2`
- **Приоритет / Доказательность / Происхождение:** **`P2`** *(класс 3 Admissibility Gate)* / **`E1`** / **`NEW`** *(выявлено первым прогоном `mutmut`; код введён в `#0149`)*
- **Нарушенный инвариант и основание:** [specs/articles.md](../../specs/articles.md) (`REQ-ART-003`, `REQ-ART-006`), [specs/system.md](../../specs/system.md) (`REQ-SYS-003`: строгий JSON RFC 8259 без `NaN`/`Infinity`), [decisions/0032](../../decisions/0032-content-limits-blocks-and-server-preview.md).
- **Объект (путь и строка):** [app/api/text_rules.py](../../app/api/text_rules.py#L141-L156) (`_count_unescaped_quotes`, вызывается в `_has_bare_non_finite_token` на стр. 160–184 и `validate_raw_json_{object,array}_bytes` на стр. 188–246); тесты [app/api/tests/test_api_validation.py](../../app/api/tests/test_api_validation.py) и [tests/infra/perf/test_article_serialization.py](../../tests/infra/perf/test_article_serialization.py#L210).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** в `articles.article_preview` или `articles.body` лежит невалидный RFC 8259 JSON с экранированным слэшем или парой кавычек перед голым `NaN`/`Infinity` (`{"a":"\\","b":NaN}`, `{"a":"\"\\","b":NaN}`, `{"a":"\"\"","b":NaN}`, `{"a":"x\\","b":Infinity}`, `{"a":"NaN","b":NaN}`), и в `_count_unescaped_quotes` внесена любая из 8 выживших мутаций (`mutmut_3`, `6`, `26`, `32`, `33`, `35`, `37`, `48`, например `backslashes = 1` → `2` или `idx = esc - 1` → `esc + 1`).
  - **WHEN** вызываются `validate_raw_json_object_bytes` / `validate_raw_json_array_bytes` и запускаются все unit- и e2e-тесты (`make mutate` + `make mutate-e2e`).
  - **THEN** Rust-валидатор `pydantic_core`/`jiter` пропускает `{"a":"\\","b":NaN}` как валидный `{}` (`E1`), сломанная `_count_unescaped_quotes` возвращает нечётное число кавычек (`5` вместо `6`), голый `NaN`/`Infinity` уходит в HTTP-ответ клиенту, а **все 8 мутантов выживают** — ни один тест в `app/` и `tests/`, ни Pydantic, ни `guard`/`import-linter` поломку не ловят.
- **Первопричина и аналогичные места:** у `_count_unescaped_quotes` 0 прямых unit-тестов (все 49 мутантов — `no tests` в `mutmut_core.txt`), а негативные кейсы `test_article_serialization.py:355-366,407-411` не комбинируют `\\` / `\"\"` с голым `NaN`/`Infinity`. Затрагивает и `validate_raw_json_object_bytes` (`article_preview`), и `validate_raw_json_array_bytes` (`body`).
- **Критерий устранения и храповик:** добавить в `app/api/tests/test_api_validation.py` параметризованные негативные и позитивные unit-тесты на `_count_unescaped_quotes` / `validate_raw_json_{object,array}_bytes` (`{"a":"\\","b":NaN}`, `{"a":"\"\\","b":NaN}`, `{"a":"\"\"","b":NaN}`, `{"a":"x\\","b":Infinity}`, `{"a":"NaN","b":NaN}`, `[{"type":"text","content":"x\\\\\"NaN\""}]`) и убедиться, что `make mutate TARGET="app.api.text_rules.x__count_unescaped_quotes*"` убивает все 8 логических мутантов.
- **Решение:** **`BACKLOG`** (задача `#0190`).

#### `AUD-20261228-dffae52-004` — Нет детерминированных тестов на включительную границу равенства `lower_rating == upper_rating` и `lower_date == upper_date`
- **Пункт программы:** `A12.2`
- **Приоритет / Доказательность / Происхождение:** **`P2`** *(класс 3 Admissibility Gate)* / **`E2`** / **`MISSED`** *(выявлено `mutmut`)*
- **Нарушенный инвариант и основание:** [specs/articles.md](../../specs/articles.md) (`REQ-ART-005`: включительные границы `>=` / `<=` для `lower_rating`/`upper_rating` и `lower_date`/`upper_date`).
- **Объект (путь и строка):** [app/api/schemas/articles.py](../../app/api/schemas/articles.py#L277-L293) (`_collect_rating_bounds_errors`) и [app/api/schemas/articles.py](../../app/api/schemas/articles.py#L339-L354) (`_collect_chrono_bounds_errors`); тесты [app/api/tests/test_api_validation.py](../../app/api/tests/test_api_validation.py#L328-L339), [tests/spec/contracts/test_article_feeds_contract.py](../../tests/spec/contracts/test_article_feeds_contract.py#L112-L115), `tests/spec/routes/test_articles_{new,popular,personal}.py`.
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** в `app/api/schemas/articles.py:282` или `:344` сравнение `>` заменено на `>=` (выжившие в `mutmut_core.txt`: `_collect_rating_bounds_errors__mutmut_5`, `_collect_chrono_bounds_errors__mutmut_6`).
  - **WHEN** клиент отправляет `GET /articles/popular?lower_rating=1&upper_rating=1`, `GET /articles/new?lower_date=1000&upper_date=1000` или `GET /articles/personal?lower_rating=0&upper_rating=0`.
  - **THEN** вместо `200 OK` по `REQ-ART-005` сервер возвращает `422 /errors/validation`, а полный `make verify` и `make test` остаются полностью зелёными (по `grep` во всём `app/` и `tests/` проверяются только строго неравные пары `0..1`, `1..2`, `-5..0`, `-10..10` и `5..1`).
- **Первопричина и аналогичные места:** проверялись только непустые интервалы `lower < upper` и инвертированные `lower > upper`. Аналог в нижнем слое — `app/db/article.py:777-784` (`_validate_feed_args`).
- **Критерий устранения и храповик:** добавить детерминированные unit/contract тесты на `lower_rating == upper_rating` (для всех 3 лент) и `lower_date == upper_date` (для `new` и `personal`) в `app/api/tests/test_api_validation.py` (и при желании в `test_article_feeds_contract.py`), подтвердить убийство обоих мутантов через `make mutate TARGET="app.api.schemas.articles.*"`.
- **Решение:** **`BACKLOG`** (задача `#0191`).

#### `AUD-20261228-dffae52-005` — Конфликт `source` и `include` в `[tool.coverage.run]` исключает `start.py` из замера покрытия `make test-cov`
- **Пункт программы:** `A13.1`
- **Приоритет / Доказательность / Происхождение:** **`P2`** *(класс 2 Admissibility Gate)* / **`E1`** / **`INTRODUCED`** *(в `#0182`/`#0183`, коммиты `f47c078`, `08a9fac`)*
- **Нарушенный инвариант и основание:** заявленный охват `coverage.py` в [pyproject.toml](../../pyproject.toml#L203-L209) и [quality/check_coverage.py](../../quality/check_coverage.py#L72-L80) (`Tier 3`: 7 файлов, включая `start.py`).
- **Объект (путь и строка):** [pyproject.toml](../../pyproject.toml#L207-L208) (`source = ["app"]` вместе с `include = ["app/*", "start.py"]`), [quality/check_coverage.py](../../quality/check_coverage.py#L72-L80).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** в `pyproject.toml:207-208` заданы одновременно `source = ["app"]` и `include = ["app/*", "start.py"]`.
  - **WHEN** выполняется `make test-cov`.
  - **THEN** `coverage.py` дважды печатает `CoverageWarning: --include is ignored because --source is set (include-ignored)` (`quality/.cache/coverage_report.txt:113,192`), а `check_coverage.py` отчитывается по `Tier 3` с `files=6` вместо `7` (`quality/.cache/coverage_report.txt:481`) — `start.py` полностью исключён из `coverage.json` и контроля покрытия.
- **Первопричина и аналогичные места:** в `coverage.py` опция `source` имеет приоритет и молча отбрасывает `include`.
- **Критерий устранения и храповик:** устранить конфликт `source`/`include` в `pyproject.toml:207-208` (оставить единую непротиворечивую конфигурацию, включающую `app/*` и `start.py`), убедиться в исчезновении `CoverageWarning` и наличии `files=7` для Tier 3 в `make test-cov`, закрепить проверкой `start.py` в `quality/tests/test_quality_scripts.py`.
- **Решение:** **`BACKLOG`** (задача `#0188`).

#### `AUD-20261228-dffae52-006` — Пробелы контрактов `import-linter` в `pyproject.toml` позволяют нарушениям границ слоёв проходить `make verify`
- **Пункт программы:** `A01.1`
- **Приоритет / Доказательность / Происхождение:** **`P2`** *(класс 2 Admissibility Gate)* / **`E1`** / **`INCOMPLETE`** *(от `#0154` / `AUD-20261221-0456784-006`, коммит `c79fddd`)*
- **Нарушенный инвариант и основание:** [ARCH_INVARIANTS.md](../../ARCH_INVARIANTS.md#L7) (однонаправленные границы слоёв под контролем `import-linter`), [decisions/0019](../../decisions/0019-accepted-risks-and-open-backlog.md) §1.1.4.
- **Объект (путь и строка):** [pyproject.toml](../../pyproject.toml#L80-L183) (контракты C1–C7 и отсутствующие контракты для `app.api.schemas`, `app.api.validation`, `app.api.openapi`, `app.api.shared`).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** текущие 7 контрактов `[[tool.importlinter.contracts]]` в `pyproject.toml:80-183`.
  - **WHEN** в существующие модули добавляется любое из следующих нарушающих границы слоёв рёбер (проверено `E1` через `grimp.build_graph("app", ...)` + `ForbiddenContract.check()`):
    1. `app.api.schemas.users` → `flask`, `werkzeug`, `app.backend`, `app.api.routes`, `app.api.shared` или `sqlalchemy`;
    2. `app.api.validation` → `app.db.scheme`, `sqlalchemy` или `app.backend`;
    3. `app.api.openapi` → `app.backend` или `flask`; `app.api.shared` → `app.backend` или `app.api.routes`;
    4. `app.db.scheme.user` → `werkzeug`, `pydantic`, `flask_cors`, `app.config` или `app.request_status`;
    5. `app.db.article` / `app.backend` → `werkzeug`, `pydantic` или `flask_cors`;
    6. `app.api.routes.users` → `app.db.init_db` или `app.db.rows`.
  - **THEN** все 7 контрактов возвращают `kept=True`, и `make verify` проходит без ошибок.
- **Измеримое инженерное последствие:** в текущем `HEAD dffae52` фактических нарушений `0`, но `14` из `72` prod-модулей не входят ни в один `source_modules`, а нижние слои не защищены от `werkzeug`/`flask_cors`/`pydantic`, что позволяет новой фиче незаметно нарушить границы слоёв.
- **Первопричина:** в `#0154` контракты добавлялись точечно под конкретные замечания `006`, не охватив все пакеты `app.api.*` и не выровняв `werkzeug`/`flask_cors`/`pydantic` по слоям.
- **Критерий устранения и храповик:** расширить `[[tool.importlinter.contracts]]` в `pyproject.toml` с учётом легитимных зависимостей (`schemas.{base,articles} -> db.*`, `shared -> db.*`, `validation -> db.article.SerializedJson`, `openapi -> db.scheme.base.INT32_MAX`), уточнить комментарий C7 для `app.api.validation` и закрепить синтетической проверкой графа `grimp` в `quality/tests/test_quality_scripts.py`.
- **Решение:** **`BACKLOG`** (задача `#0189`).

#### `AUD-20261228-dffae52-007` — Spec drift в `REQ-SYS-002` (`specs/system.md`): `37` операций вместо `39` и требование побайтового совпадения ответа `GET /openapi.json` с `server/openapi.json`
- **Пункт программы:** `A16.3`
- **Приоритет / Доказательность / Происхождение:** **`P2`** *(класс 5 Admissibility Gate: spec drift с `REQ-ID`)* / **`E1`** / **`INCOMPLETE`** *(при закрытии `#0173`, коммит `282cab2`, обновлена `specs/articles.md`, но пропущена `specs/system.md`)*
- **Нарушенный инвариант и основание:** [specs/system.md](../../specs/system.md#L33) (`REQ-SYS-002`), [specs/README.md](../../specs/README.md), [AGENTS.md](../../AGENTS.md) п. 8.
- **Объект (путь и строка):** [specs/system.md](../../specs/system.md#L33) vs [app/api/routes/openapi.py](../../app/api/routes/openapi.py#L48-L53), [app/api/registry.py](../../app/api/registry.py), [openapi.json](../../openapi.json), [tests/spec/routes/test_openapi.py](../../tests/spec/routes/test_openapi.py#L40).
- **Воспроизводимый сценарий (`GIVEN / WHEN / THEN`):**
  - **GIVEN** текущая сборка сервера на `HEAD dffae52` (`39` маршрутов в `app/api/registry.py` и `server/openapi.json`).
  - **WHEN** клиент запрашивает `GET /openapi.json` и сверяет результат с `REQ-SYS-002` (`specs/system.md:33`).
  - **THEN** в реестре и `openapi.json` содержится **39** операций (а не `37`, как требует `REQ-SYS-002`), а HTTP-ответ `GET /openapi.json` имеет размер `67 315` байт (компактный JSON) против `114 189` байт файла `server/openapi.json` (`indent=2, sort_keys=True` + `\n`): побайтовое сравнение `resp.data == open("openapi.json", "rb").read()` ложно (`False`), хотя JSON-структура полностью совпадает (`resp.get_json() == json.loads(...)` → `True`).
- **Первопричина и аналогичные места:** число `37` устарело после разделения лент в `#0173` (`+2` операции), а формулировка «побайтово идентичной» смешала контракт генерации `render_openapi_json() == server/openapi.json` (`test_openapi_contract.py:39-44`) с ответом `GET /openapi.json` (`test_openapi.py:40`). Проверены все остальные `REQ-ID` в `specs/{auth,users,articles,comments}.md` — аналогичного drift нет.
- **Критерий устранения и храповик:** Direct Patch в `specs/system.md:33` — заменить жёсткое `37` на актуальные `39` (или ссылку на полный реестр операций) и явно разделить JSON-эквивалентность ответа `GET /openapi.json` и побайтовую детерминированность файла `server/openapi.json` (`make openapi`). Существующие тесты `test_openapi_contract.py` и `test_openapi.py` уже детерминированно закрепляют оба свойства.
- **Решение:** **`FIX NOW`** *(быстрый Direct Patch без изменения кода; задача `#0192`)*.

---

## 6. Гипотезы `E3`

1. **`E3-1` (`A12.2`, `app/api/text_rules.py:72-91` — `exceeds_max_depth`):** в Прогоне 1 (`mutmut_core.txt`) выжили граничные мутанты `mutmut_7` и `mutmut_13` (`next_depth > max_depth` → `>=`) и `mutmut_2` (`depth=1`), а Прогон 2 до них не дошёл. *Способ проверки:* после починки `AUD-20261228-dffae52-002` выполнить `make mutate-e2e TARGET="app.api.text_rules.x_exceeds_max_depth*"` (проверить, есть ли тест на точную глубину `64` = OK vs `65` = reject в JSON-входе `parse_body`).
2. **`E3-2` (`A12.2`, `app/api/text_rules.py:64,106` — `_contains_nul` и `contains_non_finite_float` в ключах `dict`):** в Прогоне 1 выжили мутанты `stack.append(None)` для ключа `dict`, а Прогон 2 до них не дошёл. *Способ проверки:* `make mutate-e2e TARGET="app.api.text_rules.x__contains_nul*"` и `TARGET="app.api.text_rules.x_contains_non_finite_float*"` после починки `002`.
3. **`E3-3` (`A12.2` — непроверенный остаток `352` мутантов `no tests` из Прогона 1):** в частности `app.api.routes.articles.{build_feed_response,extract_feed_filters}` (`129`), `app.backend.{feed_get,_reaction_accessors}` (`72`), `app.api.schemas.base.{make_not_blank_validator,make_no_edge_whitespace_validator}` (`32`), `app.api.validation.validate_path_text` (`18`), `app.api.text_rules._encode_utf8_chunked` (`17`), `app.api.shared.{configure_cors,parse_cors_origins}` (`16`), `app.api.schemas.auth.validation_detail` (`8`). *Способ проверки:* прогнать точечный `make mutate-e2e` по этим 352 мутантам после починки `AUD-20261228-dffae52-002` (на этапе `recheck`).

---

## 7. Обязательный план устранения (`P0`–`P2`)

*(По поручению пользователя по этому плану оформлены 7 задач `#0186`–`#0192` в `server/changes/` и добавлены в [ROADMAP.md](../../changes/ROADMAP.md).)*

### Этап 1. Блокеры `P1` (обязательно ДО перехода к продуктовым фичам `0175`–`0177`)

| № | Задача | AUD | Приоритет | Зависимости | Область и границы | Инвариант и проверяемые AC | Аналогичные пути и храповик |
|---|---|---|---|---|---|---|---|
| 1 | `#0186` | `AUD-20261228-dffae52-001` | **`P1`** | — | Закрыть обход `413` при `Transfer-Encoding: chunked > 2 МиБ` (`app/api/errors.py`, `decorators.py`, `validation.py`, `text_rules.py`, `tests/spec/routes/test_logging.py`, `app/api/tests/test_decorators.py`, при необходимости уточнить `decisions/0030` / `specs/system.md`) | **Инвариант:** `REQ-SYS-004`. **AC-01:** `POST /articles` с chunked валидным JSON + пробелы `2 МиБ + 1 Б` и строкой `2 МиБ + 1 Б` возвращают `413` (`application/problem+json`, `type: "about:blank"`) без создания статьи. **AC-02:** `GET /health` с chunked телом `> 2 МиБ` возвращает `413`. **AC-03:** `2 МиБ` ровно проходит, `Result: 413 Request Entity Too Large` пишется в лог | Все 39 маршрутов (`parse_body` + `unexpected_body_errors`). Храповик: реальный chunked e2e-тест против Gunicorn + unit-тест с `BytesIO` + `wsgi.input_terminated=True` |
| 2 | `#0187` | `AUD-20261228-dffae52-002` | **`P1`** | — *(после фикса проверить `E3-1`–`E3-3`)* | Добавить teardown-очистку БД и триггеров в `tests/conftest.py` (`in_process_server`, `server`, `fail_write`) и `test_nickname_rules.py:495`; опционально добавить в `make mutate-e2e` режим отбора только не убитых в Прогоне 1 мутантов и обновить хронометраж в `docs/audit-methodology.md` | **Инвариант:** `A12.3`, `A13.1`. **AC-01:** `pytest tests/spec/routes/test_articles.py::test_articles_post tests/infra/perf/test_query_efficiency.py::test_pages_get_uses_constant_query_count_and_no_body` проходит. **AC-02:** `make mutate-e2e TARGET="app.api.routes.articles.*"` проходит `clean tests` без ошибок. **AC-03:** после `fail_write` и `test_nickname_rules.py` в БД не остаётся триггеров | Проверить также порядок `tests/security/e2e` → `tests/security/db`. Храповик: регрессионный тест порядка + прогон `mutmut-e2e` на `E3-1`–`E3-3` в `recheck` |

### Этап 2. Обязательный долг `P2` (допускает параллельную разработку `0175`–`0177` после снятия `P1`)

| № | Задача | AUD | Приоритет | Зависимости | Область и границы | Инвариант и проверяемые AC | Аналогичные пути и храповик |
|---|---|---|---|---|---|---|---|
| 3 | `#0192` | `AUD-20261228-dffae52-007` | **`P2`** | — | Direct Patch `specs/system.md:33` (`REQ-SYS-002`) | **Инвариант:** `REQ-SYS-002` ↔ `openapi.json`. **AC-01:** число операций соответствует `39` (или реестру), разделены JSON-эквивалентность `GET /openapi.json` и побайтовая детерминированность `server/openapi.json` | Проверены все 5 `specs/*.md`. Храповик: `test_openapi_contract.py` + `test_openapi.py` |
| 4 | `#0190` | `AUD-20261228-dffae52-003` | **`P2`** | — | Добавить unit-тесты на экранированные слэши/кавычки в `_count_unescaped_quotes` (`app/api/tests/test_api_validation.py`) | **Инвариант:** `REQ-ART-003`/`006`, `REQ-SYS-003`. **AC-01:** кейсы `{"a":"\\","b":NaN}`, `{"a":"\"\\","b":NaN}`, `{"a":"\"\"","b":NaN}`, `{"a":"x\\","b":Infinity}`, `{"a":"NaN","b":NaN}` и позитивный `x\\\"NaN\"` проходят. **AC-02:** `make mutate TARGET="app.api.text_rules.x__count_unescaped_quotes*"` убивает все 8 логических мутантов | Проверить `validate_raw_json_object_bytes` и `validate_raw_json_array_bytes`. Храповик: `pytest` + `mutmut` |
| 5 | `#0191` | `AUD-20261228-dffae52-004` | **`P2`** | — | Добавить детерминированные тесты на `lower_rating == upper_rating` и `lower_date == upper_date` (`app/api/tests/test_api_validation.py`, `tests/spec/contracts/test_article_feeds_contract.py`) | **Инвариант:** `REQ-ART-005`. **AC-01:** равенство границ принимается для всех 3 лент (`popular`/`new`/`personal`). **AC-02:** `make mutate TARGET="app.api.schemas.articles.*"` убивает оба мутанта `>` → `>=` | Проверить также `app/db/article.py:777-784`. Храповик: `pytest` + `mutmut` |
| 6 | `#0188` | `AUD-20261228-dffae52-005` | **`P2`** | — *(нужен `approved_protected.json` для `pyproject.toml`)* | Устранить конфликт `source` + `include` в `[tool.coverage.run]` (`pyproject.toml:207-208`) | **Инвариант:** `A13.1`, `quality/check_coverage.py:72-80`. **AC-01:** в `make test-cov` исчезает `CoverageWarning: include-ignored`. **AC-02:** `Tier 3` включает `start.py` (`files=7`) | Проверить отсутствие попадания `*/tests/*` в `coverage.json`. Храповик: тест в `quality/tests/test_quality_scripts.py` + `make test-cov` |
| 7 | `#0189` | `AUD-20261228-dffae52-006` | **`P2`** | — *(нужен `approved_protected.json` для `pyproject.toml`)* | Расширить контракты `import-linter` (`pyproject.toml:80-183`) для `app.api.{schemas,validation,openapi,shared}` и запретов `werkzeug`/`flask_cors`/`pydantic`/`app.db.{init_db,rows}` | **Инвариант:** `ARCH_INVARIANTS.md:7`. **AC-01:** все 6 синтетических нарушающих импортов из карточки `006` отклоняются `lint-imports`. **AC-02:** текущий код проходит `make verify` | Обновить комментарий C7 для `app.api.validation`. Храповик: `lint-imports` + синтетический тест `grimp` в `quality/tests/` |

---

## 8. Краткий блок `P3` (гигиена; не оформлять задачами и записями в `ROADMAP.md`)

- **Инфраструктура / DX:** `Makefile:5` (`make help` regex `^[a-zA-Z_-]+:` пропускает `mutate-e2e` из-за цифры `2`); `app/log.py` (`@log.timer` использует `datetime.now()` вместо `time.monotonic()`, что дало отрицательную дельту `-1 day, 23:59:52` при скачке NTP во время прогона); `Makefile:154` перезаписывает `/app/pyproject.toml` внутри `server-test` на месте.
- **Документация:** `specs/system.md:117` (`REQ-SYS-007` пишет `log/server_api.log` без оговорки про `stdout` в Gunicorn и без маркера `<non-dict>`); `CLAUDE.md:7-12` (не перечислены `/plan-change` и `/run-change`); `.agents/skills/dailytelefrog-db-schema/SKILL.md:51,53` (старый путь `app/db/tests/test_scheme.py`); старые пути `src/` в исторических ADR и комментарий `16 МБ` в `app/api/decorators.py:54`.
- **Код и тесты:** `app/db/article_feed.py:157` (`decode_cursor` допускает паддинг `=` без риска `500`/утечки/порчи данных); `pyproject.toml:193-201` (`author_preview` и `blocked_tags` избыточны в `[tool.vulture].ignore_names`); `tests/spec/routes/test_nickname_rules.py:369-550` (тесты гонок лежат в `spec/routes` вместо `security/e2e`); отсутствие прямого негативного теста на дубль `(path, method)` в `registry.py` и на сырые UTF-8 байты (`ensure_ascii=False`) в `articles_item.py`; `app/db/scheme/user_relation.py` (запрет самосвязи только в Python); проверка `information_schema.COLUMNS.COLLATION_NAME` в `test_canonical_enum_types.py` только для 2 из 4 таблиц; мелкие нерасходящиеся дубли и защитные ветви из [§4](#принятые-риски-accepted-и-отсечения-anti-drift).

---

## 9. Метрики аудита

- **Открытые уникальные подтверждённые нарушения (`P0`–`P2`):** **`P0 = 0`**, **`P1 = 2`**, **`P2 = 5`** (всего **7** уникальных нарушений; `E1 = 6`, `E2 = 1`).
- **`INSUFFICIENT_EVIDENCE` / `NOT CHECKED`:** **`0`** / **`0`**.
- **Покрытие программы `v2`:** **`48 / 48` (100%)** применимых пунктов полностью определены (**`41` `PASS`**, **`7` `FAIL`**, `0` `N/A`, `0` `NOT CHECKED`, `0` `INSUFFICIENT_EVIDENCE`; в `A12.2` явно выделен непроверенный остаток `352` мутантов `mutmut-e2e`, заблокированный `AUD-20261228-dffae52-002`).
- **Доли происхождения (от 7 уникальных подтверждённых нарушений `P0`–`P2`):**
  - `INTRODUCED`: **`2 / 7` (`28.6%`)** (`002`, `005`);
  - `INCOMPLETE`: **`2 / 7` (`28.6%`)** (`006` от `#0154`, `007` от `#0173`);
  - `MISSED`: **`2 / 7` (`28.6%`)** (`001`, `004`);
  - `NEW`: **`1 / 7` (`14.3%`)** (`003` — впервые найдено `mutmut`);
  - `REGRESSION`: **`0 / 7` (`0.0%`)**.
- **Доля устранения (`VERIFIED` среди заявленных исправлений):** нет данных (режим `baseline`; из 18 закрытых задач после `2026-12-21` — `0` регрессий, `1` неполное закрытие `#0154` → `006`).
- **Опровергнутые кандидаты и гипотезы:** **`5`** (включая `E3` длинных строк `1 200` символов в MySQL strict mode, `E3-1`/`E3-2`/`E3-3` группы БД по `EXPLAIN ANALYZE`, и 69 эквивалентных/защитных выживших мутантов, отфильтрованных как `P3`).
- **Отсечённые правилом `ANTI-DRIFT` / `ACCEPTED`:** **`8`** категорий (см. таблицу в [§4](#принятые-риски-accepted-и-отсечения-anti-drift)).
- **Следующий контроль исправлений:** компактный режим `recheck` по [.agents/prompts/architectural-audit.md](../../.agents/prompts/architectural-audit.md) после закрытия `AUD-20261228-dffae52-001`–`007` и допрогона `E3-1`–`E3-3`.
