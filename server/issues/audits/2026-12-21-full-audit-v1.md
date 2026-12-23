# Полный архитектурный аудит сервера (`server/`)

**Вердикт:** **BLOCKED** перед переходом к продуктовым фичам ядра платформы ([0086-public-user-profile-endpoint.md](../done/0086-public-user-profile-endpoint.md), [0087-article-edit-endpoint.md](../done/0087-article-edit-endpoint.md), [0005-article-drafts.md](../done/0005-article-drafts.md), [0003-communities.md](../done/0003-communities.md)).

**Точный список препятствий (блокеры):**
- **`AUD-20261221-0456784-001` (P1, E1, `A10.3`)** — существенная измеренная деградация CPU и памяти на горячих путях чтения `GET /articles/{id}` и `GET /articles`: уже валидированный и сохранённый в MySQL JSON (`Article.body` до 16 МБ, `ArticlePreview.preview_content` до 64 КБ × 50) проходит 5 проходов (`json.loads` → рекурсивная валидация `JsonValue` в Pydantic `model_validate` → `model_dump` → `json.dumps` → строковая конкатенация). На допустимой контрактом статье `15.12 МБ` один гостевой `GET /articles/{id}` занимает **`3 929.3 мс` CPU и `140.5 МБ` пиковой RAM** (на `4.03 МБ` — **`998.7 мс` / `37.5 МБ`**; на ленте `50 × 60 КБ` — **`492.3 мс` / `18.5 МБ`**), позволяя 4 параллельным неавторизованным запросам полностью забить все 4 синхронных воркера Gunicorn.

Блокеров по безопасности, авторизации, правам доступа, транзакциям, конкурентности, целостности БД, штатному запуску и доверию к тестам **нет** (`P0 = 0`, контуры `A04`–`A07`, `A09`, `A11`, `A14.2`–`A14.3` полностью зелёные). Помимо единственного `P1`, выявлено **21 обязательное нарушение уровня `P2`** (допускают параллельную продуктовую разработку после снятия `P1`; при этом `AUD-20261221-0456784-002` и `AUD-20261221-0456784-003` напрямую ускоряют ближайшую фичу `0086`).

---

## 1. Шапка проверки

- **Режим:** полный архитектурный аудит (strict read-only; код, тесты, задачи, ADR и `ROADMAP.md` не изменялись; допустимы только локальные кэши `quality/.cache/audit_snapshot.md`).
- **Дата:** `2026-12-21`
- **Версия программы:** `v1` ([audit-methodology.md](../../docs/audit-methodology.md), [audit-checklist.md](../../docs/audit-checklist.md), 48 пунктов).
- **Цель следующего этапа:** переход к продуктовым фичам ядра платформы (`0086` публичный профиль `GET /users/{username}`, `0087` редактирование статей, `0005` черновики, `0003` сообщества).
- **SHA проверяемого состояния:** `0456784e07f7a963fa720961ea48014063325eb1` (`main`).
- **Незакоммиченные и неотслеживаемые изменения:** до старта и после завершения аудита `git rev-parse HEAD` = `0456784e07f7a963fa720961ea48014063325eb1`, `git status --short` содержал только ранее сохранённый неотслеживаемый отчёт `?? issues/audits/2026-12-21-regression-audit-v1-0456784.md` (до записи текущего отчёта). Изменений в отслеживаемых файлах нет.
- **Окружение:** Linux, Python `3.12` (`.venv`), Docker `29.1.3`, MySQL `8.4.13` (`READ COMMITTED`, `ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,...`, `utf8mb4_0900_ai_ci`), Pydantic `2.14.4`, Flask `3.1.3`, Gunicorn `27.0.1`.
- **Независимость поиска:** выполнены 6 параллельных независимых проходов read-only субагентами (`research`) с чистым контекстом без доступа к прошлым отчётам (`issues/audits/`, `issues/REJECT_LOG.md`, `issues/done/`, открытые тикеты):
  1. API (`A02`, `A03`, `A11`);
  2. Безопасность (`A04`–`A07`);
  3. БД (`A08`–`A10`);
  4. Архитектура и поддерживаемость (`A01`, `A15`);
  5. Тестирование и контроль качества (`A12`, `A13`);
  6. Инфраструктура и документация (`A14`, `A16`).
- **Выполненные команды и живые проверки координатора (в изолированном окружении):**
  - `make audit-prep` → `quality/.cache/audit_snapshot.md` (0 нарушений `C901 > 15`, `vulture`, `import-linter`, лишних пакетов, дублей AST).
  - `make verify` → **PASS** (`GUARD PASSED`, `77 passed in 22.18s`, `QUALITY GATE PASSED`).
  - Прямой `mypy`: `.venv/bin/python -m mypy src start.py tests deployment/scoped_env.py` (`Success: no issues found in 154 source files`) и `.venv/bin/python -m mypy quality` (`Success: no issues found in 10 source files`).
  - Изолированный полный `make test` (`ENV_FILE=/tmp/audit-test.env`, `TEST_NETWORK=audit-test-net`, `TEST_DB_CONTAINER=audit-db-test`, `TEST_SERVER_CONTAINER=audit-server-test`, `TEST_LOGS_DIR=/tmp/audit-test-logs`) → **PASS** (`750 passed in 96.26s` unit + `155 passed in 644.88s` e2e; exit `0`).
  - Изолированный `make run` / `init-db` / `stop` / `restart-server` (`RUN_NETWORK=audit-run-net`, `DB_CONTAINER=audit-db`, `DB_VOLUME=audit-mysql-data`, `DB_PORT=3307`, `SERVER_CONTAINER=audit-server`, `SERVER_PORT=5001`, `SERVER_IMAGE=code_server:audit-prod`): подтверждены `200 /health`, роли переменных окружения в `docker inspect`, `uid=999(appuser)` и отсутствие тестов/dev-пакетов в prod-образе, сохранность записи после повторного `init-db` и `stop`+`run`, сохранение старого контейнера при сбое сборки `restart-server`, `503 /errors/service-unavailable` без DSN при остановке `audit-db`.
  - Живые E1-проверки в MySQL `8.4.13` (`audit-server-test`): `SHOW VARIABLES` (`sql_mode`/`charset`/`collation`/`transaction_isolation`), `EXPLAIN` и `EXPLAIN ANALYZE` для 10 запросов (`Q1a`–`Q7`), замеры счётчиков SQL при `limit=5` vs `limit=50` и 50 комментариях от 50 авторов, бенчмарк CPU/RAM сериализации `GET /articles/{id}` (`200 КБ`, `1 МБ`, `4.03 МБ`, `15.12 МБ`) и `GET /articles` (`50 × 60 КБ`).
  - Живые E1-воспроизведения `quality/guard.py` во временном git-репозитории (известное изменение, `--base HEAD` со staged-only, многострочный `from pytest import` + `@unittest.skip`, не-ASCII путь `test_тест.py`), `vulture` без `src/**/tests/`, и in-memory E1-проверки парсеров `validation.py` / `_Int32Converter` / `openapi.json`.
  - После проверок все временные `audit-*` контейнеры, сети, volume, образы и `/tmp/audit-*` удалены.
- **Ограничения:** `make build-os` не пересобирался с нуля из сети (использовался локальный `os_server:1.0` для проверки `build-code` и `test-env`; дефект `OS_IMAGE` доказан статически E2). Полнота проверки 48/48 пунктов программы `v1` не ограничена.

---

## 2. Матрица покрытия (все 48 пунктов программы `v1`)

| ID | Объект и охват | Результат | Доказательство / ссылка на находку |
|---|---|---|---|
| **A01.1** | 66/66 prod-модулей `src/`, `start.py`, `pyproject.toml:58-149`, `quality/cycle_check.py` | **FAIL** | Фактический граф импортов чист (0 циклов, `import-linter` OK), но контракты в `pyproject.toml:106-148` неполны → [`AUD-20261221-0456784-006`](#aud-20261221-0456784-006) (P2) |
| **A01.2** | 25/25 файлов `src/api/routes/*.py` (37 ручек), 18 вспомогательных модулей `src/api/` | **PASS** | AST-проверка: 0 импортов `sqlalchemy`/`src.db.scheme` и 0 `query`/`select`/`execute` в routes; ORM `scheme.Article` (`src/db/article.py:501`) разбирается в `src/backend.py:113-163` и в routes не утекает |
| **A01.3** | 37/37 API-методов, 14 функций `src/backend.py`, все модули `src/db/` | **PASS** | Все 6 мутаций аккаунта/сессий используют `require_auth(session, lock_user=True)`; все 4 проекции `author_preview` идут через `src/db/user.py:1249`; 13 прямых вызовов `db.*` — одиночный CRUD без обхода правил |
| **A02.1** | 37/37 Flask `url_map`, 37/37 `registry.py`, 37/37 `openapi.json`, все `src/api/schemas/*.py` | **PASS** | `openapi.json == render_openapi_json()` побайтно; множества `(path, method)` 37=37=37; 0 битых `$ref`, 0 legacy-ключей; `test_openapi.py` PASS |
| **A02.2** | 37/37 операций: методы, статусы, `Location`, тело, идемпотентность, докстринги ADR `0004` | **FAIL** | HTTP-семантика, `201`+`Location` и идемпотентность соблюдены (37/37), но в `src/api/routes/comments_like.py:46,77` отсутствуют обязательные секции докстринга ADR `0004` → [`AUD-20261221-0456784-005`](#aud-20261221-0456784-005) (P2) |
| **A02.3** | `errors.py`, `request_status.py`, `shared.py`, `decorators.py`, CORS, `OPTIONS`, `404`/`405`/`413`/`500` | **PASS** | E1 `test_client()` + `make test`: Problem Details (RFC 9457) на всех ошибках, `errors` только при 422, `413 > 400 > 422`, fail-closed CORS при пустом `CORS_ORIGINS`, `OPTIONS` → `200` пустое тело |
| **A03.1** | 12/12 таблиц `src/db/scheme/*.py` vs все `src/api/schemas/*.py`, `_Int32Converter`, `decode_cursor` | **PASS** | Длины `String(n)` берутся через `_col_length` (`schemas/base.py:55-68`); `MEDIUMTEXT`/`TEXT` валидируются по UTF-8 байтам; `<int:*>` `0..INT32_MAX`; `cursor` и фильтры `INT32`/`INT64` (`test_int_bounds_and_path_validation.py` PASS) |
| **A03.2** | `validation.py`, `text_rules.py`, `schemas/base.py`, `shared.py`: Unicode, NUL, JSON, глубина, числа | **FAIL** | NUL, суррогаты, `NaN`/`Infinity`, `bool`/`float`, битый JSON, глубина > 64 и 2000+ отклоняются корректно, но `parse_query_value(..., "int")` и `_Int32Converter` принимают `_`, пробелы/`\t\n\r`, `+`, `0010` и не-ASCII цифры `١٠` → [`AUD-20261221-0456784-004`](#aud-20261221-0456784-004) (P2) |
| **A03.3** | Обязательность, повторы query, дубликаты, `extra="forbid"`, `max_length`/`maxItems` (37/37) | **PASS** | `_StrictInputModel` (`extra="forbid"`, `strict=True`, запрет `null`), повторы скалярных query → `422`, дубликаты тегов по PK MySQL `1062`, лимиты списков (30/8/6/11), JSON Pointer с индексом по ADR `0031` |
| **A04.1** | Access & refresh токены (2/2), точки выпуска `login`/`refresh` (2/2), `src/db/auth.py` | **PASS** | 256-бит `secrets.token_hex(32)`, SHA-256 до SQL, UTC epoch ms (1ч/30д), ротация + ленивая очистка (`src/db/auth.py:19,48,70,184-203`). Отложенные reuse detection / rate limiting / фоновая очистка — `ACCEPTED` по ADR `0012` |
| **A04.2** | `logout`, `logout-all`, `password`, `email`, `DELETE /users/me`, `PATCH /users/me` (6/6) | **PASS** | Все 6 используют `require_auth(session, lock_user=True)` (`FOR UPDATE` на `users`); проверка владельца refresh до удаления (`403`); отзыв всех токенов при смене пароля и удалении. TOCTOU контентных записей — `ACCEPTED` по ADR `0019` §1.1 |
| **A04.3** | `require_auth` (27), `optional_auth` (5), public (5) — 37/37 маршрутов | **PASS** | Единый JOIN `access_tokens` + `User.is_deleted.is_(False)` + `expires_at` (`src/db/auth.py:160-175`); malformed/пустой `Authorization` в `optional_auth` даёт `401` (`src/api/shared.py:248-259`); `include_nonsub=false` без токена → `401` |
| **A05.1** | Матрица ролей ADR `0019` §2 по всем 37 операциям API (см. [§3](#3-матрица-ролей-adr-0019-a051)) | **PASS** | Реализованные роли (гость, залогиненный, владелец/автор, игнор-лист) соответствуют ADR `0003`/`0005`/`0008`/`0014`/`0016`/`0024`/`0028`/`0029`; платные подписчики, баны и сообщества относятся к `not-started` ADR `0013`/`0015`/`0017` |
| **A05.2** | Владение, чужой ресурс, мягко удалённые пользователь/статья/комментарий (37/37) | **PASS** | `DELETE /articles/{id}` (автор `204` / чужой `403`/`404`); `DELETE /comments/{id}` (только автор статьи, `403` автору комментария по ADR `0016`); запрет self-reaction и self-relation (`403`); корректная изоляция удалённых сущностей во всех ручках |
| **A05.3** | Все 10 response-моделей (`extra="forbid"`), `ProblemDetails`, `GET /health`, `POST /auth/login` | **PASS** | `User.password` `deferred=True` и отсутствует в проекциях; `author_preview` отдаёт только публичные поля или `{"is_deleted": True}`; `PUT /users/me/email` проверяет пароль до уникальности email; timing equalization в `login` |
| **A06.1** | 37/37 маршрутов + весь `src/` вне `routes/` | **PASS** | `commit()` (35) и `rollback()` (40) только в `src/api/routes/*.py`; в `db`/`backend` только `flush()` (27) и savepoint в `rows.py:60`; `<= 1` сессия и `<= 1` commit на запрос (`test_transactions.py` PASS) |
| **A06.2** | Все 8 многошаговых маршрутов + 4 UPSERT реакций | **PASS** | Полное покрытие реальными MySQL-триггерами `BEFORE INSERT/UPDATE/DELETE` со снимками всех таблиц в `tests/routes/test_atomicity.py:67-306` (PASS в `make test`) |
| **A06.3** | 37/37 маршрутов, `IntegrityError(1062)`, `@safe_api` | **PASS** | При `status.is_error` всегда `rollback()` + `problem_response`; при исключении контекст `Session` откатывает транзакцию до `@safe_api` (`500`); 0 случаев `2xx` после отката |
| **A07.1** | Все 9 мутаций аккаунта/Auth (`register`, `login`, `refresh`, `logout`, `logout-all`, `password`, `email`, `patch me`, `delete me`) | **PASS** | `READ COMMITTED`; единый порядок `users` PK (`FOR UPDATE`/`FOR SHARE`) → `access_tokens` → `refresh_tokens`; `authenticate(email)` перепроверяет email под PK-блокировкой (`src/db/user.py:293-312`); повторная проверка токена в `require_auth(lock_user=True)` |
| **A07.2** | Все пары из 9 Auth/account мутаций в обоих порядках | **PASS** | Нет потерянных обновлений (`PATCH /users/me` грузит `User` после `FOR UPDATE`) и дедлоков `1213` внутри контура Auth. Встречный `PUT /users/{u}/subscription\|blacklist` × `DELETE /users/me` — `ACCEPTED` по ADR `0019` §1.1.3 |
| **A07.3** | Все 15 упорядоченных + 4 барьерных гонки в `tests/routes/test_concurrency.py` и unit-тесты | **PASS** | Реальное пересечение через MySQL `GET_LOCK` + проверка `information_schema.processlist` (`pytest.fail` без пересечения) и `threading.Barrier(8)` на Gunicorn `--workers 1 --threads 8` + 7 самотестов хелперов; PASS в `make test` |
| **A08.1** | Все 12 таблиц `src/db/scheme/*.py`: PK, FK (`ondelete`), `NOT NULL`, `UNIQUE`, `CHECK` | **PASS** | Все 12 моделей сверены с инвариантами и ADR `0002`/`0005`/`0021`/`0026`; канонические `CHECK` на `utf8mb4_0900_bin` для всех 4 таблиц реакций и связей (`test_canonical_*_types.py` PASS) |
| **A08.2** | Collation, типы/диапазоны, `server_default`, `sql_mode` (`SHOW VARIABLES` в MySQL 8.4.13) | **PASS** | E1 подтверждено: `sql_mode = ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION`, `utf8mb4` / `utf8mb4_0900_ai_ci`, `READ-COMMITTED`; `server_default=false()` на 3 `is_deleted` |
| **A08.3** | Все индексы (PK, UNIQUE, вторичные, FK) vs все запросы `src/db/*.py` | **FAIL** | Базовые ленты и `articles` в `get_rating` покрыты, но: (1) `ix_articles_author_username_is_deleted` не включает `(creation_date, id)` для `include_authors`; (2) `comments(author_username)` одиночный → [`AUD-20261221-0456784-002`](#aud-20261221-0456784-002), [`AUD-20261221-0456784-003`](#aud-20261221-0456784-003) (оба P2) |
| **A09.1** | Запись и чтение реакций (`article_reactions`, `comment_reactions`) и связей (`user_relations`, `tag_relations`) во всех проекциях | **PASS** | Атомарный `INSERT ... ON DUPLICATE KEY UPDATE`, точечный `DELETE`, запрет self-reaction/self-relation (с учётом CI/диакритики), единый `SELECT` с SQL-классификацией под `READ COMMITTED` (`test_consistent_reads.py` PASS) |
| **A09.2** | Мягкое удаление (аккаунт/статья/комментарий), дерево комментариев, история имён | **PASS** | Заглушки, исключение из рейтингов/счётчиков, итеративная O(N) сборка/подсчёт/сериализация дерева, `add_if_missing` истории имён |
| **A09.3** | Рейтинг, счётчики, все фильтры `GET /articles`, границы страниц и cursor-пагинация | **PASS** | Единая формула `likes - dislikes`, независимые границы `lower_*`/`upper_*`, AND `include_tags`, приоритет ЧС, дизъюнктивный keyset с tie-breaker `id` и `LIMIT limit + 1` |
| **A10.1** | Число SQL-запросов на всех путях чтения (E1 `limit=5` vs `limit=50`, 50 комментариев/50 авторов) | **PASS** | E1 подтверждено O(1): `feed` гость `5 == 5`, `feed` auth `8 == 8`, `article` с 50 комментариями от 50 авторов — `8` (гость) / `10` (auth); `test_query_efficiency.py` PASS |
| **A10.2** | E1 `EXPLAIN` и `EXPLAIN ANALYZE` в MySQL 8.4.13 на 10 сценариях (`Q1a`–`Q7`) | **FAIL** | `Q3`–`Q7` (вкл. `exclude_tags`, `include_nonsub=false`, `BETWEEN` рейтинга, `sort_column=rating + cursor`, 30 `include_tags`, `previews_by_ids`, `from_article`) — здоровые планы; `Q1a`/`Q1b` (`include_authors`) дают `Using filesort` + чтение всех статей автора, `Q2` (`comments` в `get_rating`) читает clustered index → [`AUD-20261221-0456784-002`](#aud-20261221-0456784-002), [`AUD-20261221-0456784-003`](#aud-20261221-0456784-003) (P2) |
| **A10.3** | Объём чтения `Article.body`, сериализация и память (E1 бенчмарк `B1`–`B2`) | **FAIL** | Чтение `Article.body` изолировано в `GET /articles/{id}`, но 5-проходная пересериализация `JsonValue` сжигает **`3 929.3 мс` / `140.5 МБ`** на `15.12 МБ` `body`, **`998.7 мс` / `37.5 МБ`** на `4.03 МБ` и **`492.3 мс` / `18.5 МБ`** на `50 × 60 КБ` превью → [`AUD-20261221-0456784-001`](#aud-20261221-0456784-001) (**P1**) |
| **A11.1** | Цепочка исключений `db` → `backend` → 37/37 routes → `@safe_api` → `handle_http_exception` | **PASS** | Строгий порядок `@app.route`/`@log_request`/`@log.timer`/`@safe_api` на 37/37 маршрутах; неперехваченные исключения → `500` Problem Details без утечки текста ошибки |
| **A11.2** | Все 4 обработчика `IntegrityError` + `db/health.py` + коды MySQL `1062`/`1213`/`1406`/`1451`/`1452`/`3819`/`1048` | **PASS** | Все 4 `IntegrityError` фильтруют строго `1062` (`is_duplicate_entry_error`), прочие пробрасываются в `500`; `health.py` → `503` (E1 подтверждено) |
| **A11.3** | Тихие отказы, ложные `2xx`, логирование секретов/PII (`log.py`, `decorators.py`) | **PASS** | Тихих отказов и ложных `2xx` на HTTP нет; `Authorization`, значения тела, `detail`/`errors`, DB URL не попадают в логи (`test_logging.py`, `test_decorators.py` PASS) |
| **A12.1** | Инварианты и негативные сценарии vs тесты; 37/37 парных e2e; 0 моков/`skip`/`xfail` | **PASS** | 37/37 `api_*` имеют парные `test_*`; 0 запрещённых моков, `skip`/`xfail`, подавлений; `make test` `750 unit + 155 e2e PASS` |
| **A12.2** | Аудит силы ассертов в 10 критических доменах тестов | **FAIL** | CORS preflight-тесты не проверяют `Access-Control-Allow-Headers` (`Authorization`) и статус/Origin/тело; 4 e2e-файла содержат мягкие ассерты наличия ключей/статуса `200`/`any(pointer)` → [`AUD-20261221-0456784-012`](#aud-20261221-0456784-012), [`AUD-20261221-0456784-013`](#aud-20261221-0456784-013) (P2) |
| **A12.3** | Изоляция глобального состояния, `Engine`, CORS, `event.listen`, потоков, Gunicorn, DDL-тестов | **FAIL** | Все `event.listen` (24+), потоки, `Engine`, CORS и Gunicorn очищаются в `finally`, но `test_init_db_schema_creates_tables_idempotently` делает `drop_all(db_engine)` без `try/finally: reset_test_schema` → [`AUD-20261221-0456784-014`](#aud-20261221-0456784-014) (P2) |
| **A13.1** | Цели `verify.sh`, `quality_gate.py`, `quality_checks.py`, `pyproject.toml`, отдельно `mypy tests` | **FAIL** | `black`, `ruff`, `mypy --strict` (E1: `154` + `10` файлов, включая `tests/` — **PASS**) покрывают 100% текущих файлов, но `vulture` сканирует `src/` вместе с `src/**/tests/` и скрывает мёртвый prod-код → [`AUD-20261221-0456784-008`](#aud-20261221-0456784-008) (P2) |
| **A13.2** | `quality/guard.py`, `guard_checks.py`, `PROTECTED_*` vs `AGENTS.md` п. 5, запрет подавлений/`skip` | **FAIL** | Защищённые пути совпадают с `AGENTS.md` п. 5, но `SKIP_OR_XFAIL_RE` пропускает `@unittest.skip*`/`expectedFailure` и многострочный `from pytest import (\n skip,\n)` (E1) → [`AUD-20261221-0456784-016`](#aud-20261221-0456784-016) (P2) |
| **A13.3** | `quality/guard_git.py`, `guard.py` на известном изменении из `server/` и новые файлы | **FAIL** | Режим по умолчанию (`base_ref=None`) на ASCII-путях работает корректно (E1), но `--base <ref>` пропускает staged-only изменения, а отсутствие `-c core.quotepath=false` ломает не-ASCII пути (E1) → [`AUD-20261221-0456784-015`](#aud-20261221-0456784-015), [`AUD-20261221-0456784-017`](#aud-20261221-0456784-017) (P2) |
| **A14.1** | Сборка, запуск, `init-db`, `GET /health`, `Makefile`, Dockerfiles, `wsgi.py`, `start.py` | **FAIL** | Штатный изолированный `make run` + `init-db` + `200`/`503` `/health` работают (E1), но переопределение `OS_IMAGE` в `Makefile` игнорируется жёстким `FROM os_server:1.0` в `code_server.dockerfile` → [`AUD-20261221-0456784-018`](#aud-20261221-0456784-018) (P2) |
| **A14.2** | Перезапуск, сбой сборки `restart-server`, сохранность данных, изоляция `make test` и `test_logs/` | **PASS** | E1 подтверждено в изолированном контуре: данные переживают повторный `init-db` и `stop`+`run`; битый Dockerfile в `restart-server` оставляет прежний контейнер живым (`200 /health`); `make test` не мешает `make run` |
| **A14.3** | Все 4 `deployment/requirements*.txt`, AST-импорты 164 `.py`, состав prod-образа, `appuser`, `scoped_env.py` | **PASS** | E1 + AST: все версии запиннены, в prod-образе только prod-код и `openapi.json`, `uid=999(appuser)`, нет `pytest`/`requests`/`dotenv`/`.env`/`src/**/tests`; каждый контейнер получает только переменные своей роли без значений в `argv` |
| **A15.1** | Дубли правил, типов, длин колонок, проверки `413`, докстрингов `backend.py` | **FAIL** | Расходящиеся/несвязанные дубли `SortColumn`/`SortDirection`, парных колонок `String(64)`/`String(32)`, проверки `413` и докстрингов `backend.py` → [`AUD-20261221-0456784-007`](#aud-20261221-0456784-007), [`AUD-20261221-0456784-011`](#aud-20261221-0456784-011) (P2) |
| **A15.2** | Вызываемость всех prod-символов `src/` (66 файлов) + `start.py` и `vulture` | **FAIL** | 100% текущих prod-символов и все 9 `ErrorType` вызываются, но `vulture` сканирует `src/**/tests/` и не игнорирует `@field_validator` (E1) → [`AUD-20261221-0456784-008`](#aud-20261221-0456784-008) (P2) |
| **A15.3** | Недостижимые ветви (23 `except`, валидаторы, `Status`), сложность `C901` | **FAIL** | `C901 > 15` нет (макс. `15`), но выявлены 3 кластера недостижимых ветвей (`validation.py:191-192`, `base.py:113-114`/`text_rules.py:152-155`, `status.is_error` в `backend.py`/`routes/articles.py`/`errors.py`) → [`AUD-20261221-0456784-009`](#aud-20261221-0456784-009), [`AUD-20261221-0456784-010`](#aud-20261221-0456784-010), [`AUD-20261221-0456784-011`](#aud-20261221-0456784-011) (P2) |
| **A16.1** | Все 26 принятых ADR (`backend`/`product`) vs код и между собой с учётом `implementation` | **FAIL** | 24/26 согласованы; `0004:133` противоречит `0030`, а `0031` (и `0025`) ссылаются на удалённый параметр `indexes` и несуществующий путь `issues/0141-...` → [`AUD-20261221-0456784-019`](#aud-20261221-0456784-019), [`AUD-20261221-0456784-020`](#aud-20261221-0456784-020) (P2) |
| **A16.2** | `README.md`, `docs/*.md`, все 5 `.agents/skills/*/SKILL.md`, 15 целей `Makefile` | **FAIL** | Все ссылки и `make`-цели валидны, но: (1) выборочные e2e-команды в `docs/dev-commands.md:34-41` падают после `make test-env`/`make test-unit`; (2) `dailytelefrog-db-schema/SKILL.md:14,39` содержит неверные примеры `Text` и `create_all` → [`AUD-20261221-0456784-021`](#aud-20261221-0456784-021), [`AUD-20261221-0456784-022`](#aud-20261221-0456784-022) (P2) |
| **A16.3** | `AGENTS.md`, `ARCH_INVARIANTS.md`, `CLAUDE.md`, `issues/README.md`, `.agents/prompts/*.md` | **PASS** | 0 битых ссылок и `#`-якорей; защищённые пути, цели `black`, критерии пропуска ревьюера, группы аудита и git-команды полностью согласованы |

---

## 3. Матрица ролей ADR `0019` (`A05.1`)

Роли **«платный подписчик»** (`0013`/`0015` = `not-started`, `0014` = `partial`) и **«забаненный автором/в сообществе»** (`0016` = `partial`, `0017` = `not-started`) на текущем срезе ещё не реализованы и ведут себя как «залогиненный пользователь». Реализованные роли проверены по всем 37 операциям:

| Группа операций (кол-во) | Гость | Залогиненный (чужой) | Владелец / Автор | Пользователь с игнор-листом |
|---|---|---|---|---|
| `GET /health`, `GET /openapi.json` (2) | `200` (`503` при падении БД) | `200` (`503`) | `200` (`503`) | `200` (`503`) |
| `POST /users`, `POST /auth/login`, `POST /auth/refresh` (3) | `201`/`200`/`401`/`409` | токен не требуется (`POST /auth/refresh` по refresh-токену) | удалённый → `401` | как залогиненный |
| `POST /auth/logout`, `POST /auth/logout-all` (2) | `401` | `403` на чужой `refresh_token` | `204` | как владелец |
| `GET`/`PATCH`/`DELETE /users/me`, `PUT /users/me/email`, `PUT /users/me/password` (5) | `401` | только свой аккаунт | `200`/`204` (`403` при неверном пароле) | видит свои `blocked_*` в `GET /users/me` |
| `PUT`/`DELETE /users/{u}/subscription\|blacklist` (4) | `401` | `204`/`404` (взаимоисключение) | `PUT` на себя → `403`; `DELETE` → `204` | `PUT` переключает связь атомарно |
| `PUT`/`DELETE /tags/subscription\|blacklist` (4) | `401` | `204` (взаимоисключение) | н/п | `PUT` переключает связь атомарно |
| `POST /articles` (1) | `401` | `201` + `Location` | `201` + `Location` | `201` + `Location` |
| `GET /articles` (`include_nonsub=true` / `false`) (1) | `200` (`include_nonsub=true`) / `401` (`false`) | `200` с персональными реакциями | `200` | глобально скрывает `blocked_authors` и `blocked_tags` (даже при `include_*`) |
| `GET /articles/{id}`, `GET /articles/{id}/data` (2) | `200`/`404` (`is_liked/disliked=false`) | `200`/`404` | `200`/`404` | прямая ссылка доступна (скрытие комментариев — UI по ADR `0016`) |
| `DELETE /articles/{id}` (1) | `401` | `403` (активная) / `404` (удалённая) | `204` (идемпотентно) | как чужой / автор |
| `PUT`/`DELETE /articles/{id}/like\|dislike` (4) | `401` | `204`/`404` | `PUT` на свою → `403`; `DELETE` → `204` | `204`/`404` |
| `POST /articles/{id}/comments` (1) | `401` | `201` + `Location` / `404` / `422` | `201` / `404` / `422` | `201` / `404` / `422` |
| `GET /comments/{id}`, `GET /comments/{id}/data` (2) | `200`/`404` (структурная заглушка для удалённого) | `200`/`404` | `200`/`404` | `200`/`404` |
| `DELETE /comments/{id}` (1) | `401` | `403` (включая автора комментария по ADR `0016`/`0019`) / `404` | `204` (**только автор статьи**) | как чужой / автор статьи |
| `PUT`/`DELETE /comments/{id}/like\|dislike` (4) | `401` | `204`/`404` | `PUT` на свой → `403`; `DELETE` → `204` | `204`/`404` |

---

## 4. Сверка с историей и принятые риски

- **Предыдущий реестр `0120` и регрессии `2026-12-21`:** все 27 находок [0120-full-audit-v1-2026-12-14.md](../done/0120-full-audit-v1-2026-12-14.md) (`0121`–`0145`), пост-аудитная задача [0146](../done/0146-close-reject-log-findings.md) и обе находки [2026-12-21-regression-audit-v1.md](2026-12-21-regression-audit-v1.md) (`0147`–`0148`, закрыты в [2026-12-21-regression-audit-v1-0456784.md](2026-12-21-regression-audit-v1-0456784.md)) сохраняют статус **VERIFIED** (`0` регрессий на `0456784`).
- **Принятые риски (`ACCEPTED`, не включаются в нарушения, условия пересмотра не наступили):**
  1. [0019-accepted-risks-and-open-backlog.md](../../decisions/0019-accepted-risks-and-open-backlog.md) §1 и §1.1: миллисекундные TOCTOU-окна на контентных записях при отзыве токена / `DELETE /users/me` (`require_auth(lock_user=False)`); встречный дедлок `1213` между `PUT /users/{target}/subscription|blacklist` и `DELETE /users/me`; отсутствие лимита глубины комментариев на сервере (итеративная сборка/сериализация); запрет удаления своих комментариев; заморозка новых самописных AST-чекеров в `quality/`.
  2. [0012-account-security.md](../../decisions/0012-account-security.md): отложенные reuse detection refresh-токенов, rate limiting, фоновая очистка, проверка утёкших паролей.
  3. [0030-redact-error-response-logs.md](../../decisions/0030-redact-error-response-logs.md): ограничение Werkzeug 3.1.9 для `Transfer-Encoding: chunked` > 20 MiB без `Content-Length`.
  4. Зафиксированные в [REJECT_LOG.md](../REJECT_LOG.md) принятые `MINOR` (`0138` ×2, `0144` ×1, `0146` ×1).

---

## 5. Карточки подтверждённых находок (`P0`–`P2`)

### P1 (блокер перехода к фичам)

#### `AUD-20261221-0456784-001` — 5-проходная пересериализация и рекурсивная Pydantic-валидация тяжёлых JSON-полей в `GET /articles/{id}` и `GET /articles`
- **Пункт программы:** `A10.3`
- **Приоритет / Доказательность / Происхождение:** **P1** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** требование `A10.3` (эффективное чтение и сериализация тяжёлых полей без деградации памяти и CPU); контрастная симметрия с [0025-avoid-triple-body-serialization.md](../done/0025-avoid-triple-body-serialization.md) (однократная сериализация `body`/`preview` при записи `POST /articles`) и `ARTICLE_BODY_MAX_BYTES = 16_777_215` / `TEXT_MAX_BYTES = 65_535` ([base.py](../../src/api/schemas/base.py#L43-L45)).
- **Объект, путь и строка:**
  - [backend.py](../../src/backend.py#L150) (`"body": json.loads(article_info.body)`),
  - [article.py](../../src/db/article.py#L553) (`json.loads(preview_raw)`),
  - [articles_item.py](../../src/api/routes/articles_item.py#L178-L186) (`ArticleItemResponse.model_validate(...).model_dump(...)` → `json.dumps` → f-string конкатенация),
  - аналогично на ленте: [article.py](../../src/db/article.py#L981) + [articles.py](../../src/api/routes/articles.py#L262-L263) (`ArticlesFeedResponse.model_validate(feed).model_dump(mode="json")` на 50 `preview_content`).
- **Сценарий и воспроизведение (E1 в `audit-server-test`, Python 3.12, Pydantic 2.14.4):** чтение валидного структурированного JSON блочного редактора (`{"blocks": [...]}`), уже провалидированного на `POST /articles` и сохранённого в MySQL:
  - `200 КБ` (793 блока): **`42.1 мс`**, пик RAM **`1.84 МБ`**;
  - `1.0 МБ` (4 064 блока): **`224.0 мс`**, пик RAM **`9.37 МБ`**;
  - `4.03 МБ` (16 256 блоков): `json.loads 169.4 мс` + `Pydantic validate+dump 549.6 мс` + `json.dumps+concat 279.7 мс` = **`998.7 мс`**, пик RAM **`37.5 МБ`** (9.3×);
  - `15.12 МБ` (60 963 блока, в пределах `ARTICLE_BODY_MAX_BYTES`): `json.loads 604.8 мс` + `Pydantic validate+dump 2 200.4 мс` + `json.dumps+concat 1 124.0 мс` = **`3 929.3 мс`**, пик RAM **`140.5 МБ`** (9.3×);
  - `GET /articles` (`50 × 60 КБ` `preview_content`): `50× json.loads 94.0 мс` + `Pydantic validate+dump 251.9 мс` + `json.dumps 146.4 мс` = **`492.3 мс`**, пик RAM **`18.5 МБ`**.
- **Ожидание:** уже сериализованная в MySQL JSON-строка `Article.body` (и `preview_content`) отдаётся в HTTP-ответе без полного десериализационного круга `json.loads` → рекурсивной валидации каждого узла `JsonValue` → `model_dump` → повторного `json.dumps` (по аналогии с тем, как `comments_json` уже встраивается напрямую в `articles_item.py:181-185`).
- **Последствия:** существенная измеренная деградация на самых горячих (и доступных неавторизованному гостю!) ручках чтения; 4 одновременных гостевых запроса на одну крупную статью (15 МБ) блокируют все 4 синхронных воркера Gunicorn (`--workers 4`) на ~4 секунды каждый и потребляют ~560 МБ RAM.
- **Первопричина:** при переходе на Contract-First Pydantic v2 (`0056`/`0090`) поля `body` и `preview`/`preview_content` в response-схемах типизировали рекурсивным `dict[str, JsonValue]` и пропустили через `model_validate` + `model_dump` поверх `json.loads` из БД, хотя для `comments` в том же хендлере уже применили прямую сборку JSON.
- **Аналогичные места:** [articles_data.py](../../src/api/routes/articles_data.py#L96) (`preview` при `GET /articles/{id}/data` — ограничен 64 КБ, одиночный объект, проверить единообразие). `POST /articles` уже защищён `SerializedJson` (`0025`).
- **Связь с задачами и коммитами / причина пропуска:** `0025` закрыл только путь записи; `0056` (`fdb42c6`) добавил `model_validate` на чтение; в аудите `0120` пункт `A10.3` проверял только глубину дерева комментариев (5000 уровней), не замеряя `Article.body` и `preview_content`.
- **Критерий устранения:** на пути чтения `GET /articles/{id}` (для `body` и `preview`) и `GET /articles` (для `preview_content`) исключить повторные `json.loads` + рекурсивную валидацию `JsonValue` + `json.dumps`, сохраняя OpenAPI-контракт (`dict[str, JsonValue]` в `openapi.json`), строгую валидацию всех остальных полей ответа и защиту от повреждённого JSON в БД (если нужно — на границе или быстрая проверка). Для `15 МБ` `body` время сериализации ответа и пиковая RAM не должны превышать ~50–100 мс и ~2–3× размера строки (вместо `3 929 мс` / `140.5 МБ`).
- **Проверка от повторения:** unit-тест (по аналогии с [test_article_serialization.py](../../src/api/tests/test_article_serialization.py)) на отсутствие `json.loads`/`json.dumps` для `body` в `GET /articles/{id}` и `preview_content` в `GET /articles` + регрессионный замер времени/памяти на крупном `body`.
- **Решение и связанная задача:** **FIX NOW** (задача [0149](../0149-avoid-article-read-reserialization.md)).

---

### P2 (обязательный технический долг; допускает параллельную разработку фич после снятия P1)

#### `AUD-20261221-0456784-002` — Отсутствие `(creation_date, id)` в индексе `articles(author_username, is_deleted)` для ленты автора (`include_authors`)
- **Пункт программы:** `A08.3`, `A10.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** [0002-db-write-pattern-and-indexes.md](../../decisions/0002-db-write-pattern-and-indexes.md) (покрытие частых сортировок составными индексами без `Using filesort`), [0014-feeds-rating-and-ignore-list.md](../../decisions/0014-feeds-rating-and-ignore-list.md) (статьи автора в публичном профиле), [0028-articles-feed-filters-and-cursor-pagination.md](../../decisions/0028-articles-feed-filters-and-cursor-pagination.md) (keyset-пагинация O(limit) на глубоких страницах).
- **Объект, путь и строка:** [scheme/article.py](../../src/db/scheme/article.py#L67-L74) (`ix_articles_author_username_is_deleted`), [article_feed.py](../../src/db/article_feed.py#L225-L241).
- **Сценарий и наблюдение (E1 `EXPLAIN ANALYZE`, 600 статей, 20 авторов):** для `GET /articles?include_authors=author_0&sort_column=creation_date&sort_direction=descending&limit=10` на **обеих** страницах (`Q1a` и курсорной `Q1b`) MySQL строит `Extra: Using filesort`, читает все 20 активных статей автора по `(author_username, is_deleted)` и фильтрует курсор уже после индекса (`Filter: ((articles.creation_date < 10320) or ...)`).
- **Последствия:** при росте числа статей у активного автора каждая страница его ленты в публичном профиле (`0086`) читает и сортирует всю историю его публикаций вместо O(limit).
- **Первопричина и причина пропуска:** индекс проектировался в `0074` под `user.get_rating`; в `0120` и `0128` `EXPLAIN` проверялся только для общей ленты без `include_authors`.
- **Аналогичные места:** `ix_articles_is_deleted_creation_date_id` уже включает `(creation_date, id)`.
- **Критерий устранения:** расширить индекс до `(author_username, is_deleted, creation_date, id)` (сохраняя покрытие FK и `user.get_rating`) и обновить `test_scheme.py` / ADR `0002` / `dailytelefrog-db-schema/SKILL.md`.
- **Проверка от повторения:** `EXPLAIN` / `EXPLAIN ANALYZE` тест в `test_article_feed.py` для `include_authors=["author_0"]` (первая + глубокая курсорная страница: `type=range`, отсутствие `Using filesort`, `actual rows <= limit + 1`).
- **Решение и связанная задача:** **BACKLOG** (задача [0150](../0150-author-feed-composite-index.md), рекомендуется выполнить до или вместе с `0086`).

#### `AUD-20261221-0456784-003` — Одиночный индекс `comments(author_username)` вместо составного `(author_username, is_deleted, article_id)` в `user.get_rating`
- **Пункт программы:** `A08.3`, `A10.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED** *(в [0120](../done/0120-full-audit-v1-2026-12-14.md#L76) была оставлена без проверки как гипотеза)*
- **Нарушенный инвариант и основание:** [0002-db-write-pattern-and-indexes.md](../../decisions/0002-db-write-pattern-and-indexes.md), паритет с `ix_articles_author_username_is_deleted`.
- **Объект, путь и строка:** [scheme/comment.py](../../src/db/scheme/comment.py#L34-L36), [db/user.py](../../src/db/user.py#L888-L916), [test_scheme.py](../../src/db/tests/test_scheme.py#L258-L277).
- **Сценарий и наблюдение (E1 `EXPLAIN ANALYZE`, `Q2`):** в `user.get_rating` подзапрос по `articles` идёт покрывающим индексом (`ref=const,const`, `Extra='Using index'`), тогда как подзапрос по `comments` использует одиночный `ix_comments_author_username` (`ref=const`, `Extra='Using where'`), вычитывая строки clustered index (с `text VARCHAR(512)` и удалёнными комментариями) для фильтрации `is_deleted = false` и извлечения `article_id`.
- **Последствия:** лишние random I/O чтения clustered index при каждом вызове `GET /users/me?requested_data=rating` и будущего `GET /users/{username}` (`0086`) для активных комментаторов.
- **Первопричина и причина пропуска:** в `0074` составной индекс добавили на `articles`, но не на `comments`; `test_scheme.py:258-277` проверял только строку `articles` в `EXPLAIN user.get_rating`; в `0120` гипотеза не проверялась через `EXPLAIN`.
- **Аналогичные места:** `articles` уже покрыта.
- **Критерий устранения:** заменить `index=True` на `Comment.author_username` на `Index("ix_comments_author_username_is_deleted_article_id", "author_username", "is_deleted", "article_id")` (InnoDB добавит PK `id` → 100% `Using index` с `ref=const,const`, сохраняя покрытие FK); обновить `test_scheme.py` и документацию индексов.
- **Проверка от повторения:** проверка строки `table == "comments"` (`ref == "const,const"`, `Using index`) в `test_explain_uses_composite_indexes`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-004` — Нестрогий парсинг целых чисел в query (`parse_query_value`) и URL path (`_Int32Converter`)
- **Пункт программы:** `A03.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** [ARCH_INVARIANTS.md](../../ARCH_INVARIANTS.md) («Parse, don't validate»), [0025-native-pydantic-and-drop-options-schema.md](../../decisions/0025-native-pydantic-and-drop-options-schema.md) (`strict=True`), симметрия со строгим `bool` в query (`value in ("true", "false")`).
- **Объект, путь и строка:** [validation.py](../../src/api/validation.py#L306-L318) (`parse_query_value`, ветка `int(value)`), [shared.py](../../src/api/shared.py#L42-L72) (`_Int32Converter`, наследует regex `\d+` Werkzeug без `re.ASCII`).
- **Сценарий и наблюдение (E1 in-memory):**
  1. `GET /articles?limit=1_0`, `%2010%20`, `%0910%0a`, `%2B10`, `0010`, `%D9%A1%D9%A0` (`"١٠"`), `%EF%BC%91%EF%BC%90` (`"１０"`) преобразуются в `10` и проходят валидацию вместо `422 /errors/validation`. То же для `lower_date`, `upper_date`, `lower_rating`, `upper_rating`.
  2. `GET /articles/١` и `GET /articles/001` матчатся `_Int32Converter` в `article_id=1` вместо `404` (на всех 12 `<int:*>` маршрутах).
- **Последствия:** пропуск управляющих `\t\n\r`, подчёркиваний и не-ASCII цифр в числовые query/path параметры; неканонические URL-алиасы `/articles/001`, `/articles/١`. Угрозы `500`/SQLi нет (итоговый `int` ограничен диапазонами БД).
- **Первопричина и причина пропуска:** использование голого `int(value)` и дефолтного `IntegerConverter.regex = r"\d+"`; в `0095`/`0120` проверялись только границы переполнения `INT32`/`INT64`, но не строгий синтаксис цифр.
- **Аналогичные места:** `decode_cursor` и JSON body (`strict=True`) не затронуты.
- **Критерий устранения:** ограничить `parse_query_value(..., "int")` строгим ASCII-паттерном (например `^(?:0|-?[1-9][0-9]*)$` или `^-?[0-9]+$` — без пробелов, `\t\n\r`, `_`, `+`, не-ASCII цифр) и переопределить ASCII `regex` в `_Int32Converter` (`r"(?:0|[1-9][0-9]*)"` или `r"[0-9]+"`).
- **Проверка от повторения:** unit-тесты в `src/api/tests/` на `1_0`, `" 10 "`, `"\t10\n"`, `"+10"`, `"0010"`, `"١٠"`, `/articles/١`, `/articles/001`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-005` — Отсутствуют обязательные секции докстринга ADR `0004` в `src/api/routes/comments_like.py`
- **Пункт программы:** `A02.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** [0004-rest-api.md](../../decisions/0004-rest-api.md) («Правило для агента», п. 3: обязательные секции `Принимает`, `Отдает`, `Ошибки`, `Контракт`).
- **Объект, путь и строка:** [comments_like.py](../../src/api/routes/comments_like.py#L46-L54) (`api_comments_like_put`), [comments_like.py](../../src/api/routes/comments_like.py#L77-L85) (`api_comments_like_delete`).
- **Сценарий и наблюдение (E2):** единственные 2 из 37 маршрутов `api_*`, содержащие только сокращённые `Args:`/`Returns:` без `Принимает`, `Отдает`, `Ошибки`, `Контракт` (в парном `comments_dislike.py` все 4 секции есть).
- **Последствия:** неполная контрактная документация кода; расхождение с ADR `0004`.
- **Первопричина и причина пропуска:** упущено при рефакторинге файла (`0040`/`0056`), не проверялось автоматикой и пропущено в `0120`.
- **Аналогичные места:** AST-проверка 37/37 `api_*` — в остальных 35 секции присутствуют.
- **Критерий устранения:** дополнить докстринги обеих функций в `comments_like.py` по образцу `comments_dislike.py`.
- **Проверка от повторения:** сверка в `src/api/tests/` или при ревью по ADR `0004`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-006` — Пробелы в контрактах `import-linter` (`src.db.*` поимённо и отсутствие запрета `src.api.routes -> src.db.scheme / sqlalchemy`)
- **Пункт программы:** `A01.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** [ARCH_INVARIANTS.md](../../ARCH_INVARIANTS.md#L7) (`api/routes → backend → db → db/scheme`, контролируется `import-linter`).
- **Объект, путь и строка:** [pyproject.toml](../../pyproject.toml#L106-L148).
- **Сценарий и наблюдение (E2):** (1) контракт изоляции `src.db.scheme` перечисляет 8 текущих модулей `src.db.*` вручную — любой новый модуль (`src/db/community.py`, `src/db/draft.py`) не попадёт под защиту; (2) нет контракта, запрещающего `src.api.routes` (и вспомогательным `src.api.{errors,decorators,registry,text_rules}`) прямой импорт `src.db.scheme` или `sqlalchemy`.
- **Последствия:** на текущем срезе нарушений 0, но при развитии новых доменов (`0086`/`0087`/`0005`/`0003`) нарушение границ слоёв пройдёт мимо `make verify`.
- **Первопричина и причина пропуска:** статический перечень в `type = "forbidden"` в `0104`; в `0120` проверялся только зелёный прогон `import-linter`, не полнота контрактов.
- **Аналогичные места:** контракты `src.backend` и `src.log` в `pyproject.toml:58-105` оформлены корректно.
- **Критерий устранения:** добавить `forbidden`-контракт `src.api.routes -> [src.db.scheme, sqlalchemy]` и закрыть автоматическое покрытие новых модулей `src.db.*` (через `layers`/маску в `import-linter` или тест полноты в `quality/tests/`).
- **Проверка от повторения:** тест в `quality/tests/` на актуальность/покрытие контрактов `import-linter` (при согласовании `ALLOW_PROTECTED_PATHS`).
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-007` — Несвязанные дубли типов сортировки, парных длин колонок БД и проверки `413`
- **Пункт программы:** `A15.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED** *(дубль проверки `413` — `INTRODUCED` в `0132`, коммит `82757f2`)*
- **Нарушенный инвариант и основание:** единый источник правды для констант, типов и лимитов (`ARCH_INVARIANTS.md`, ADR `0007`/`0025`).
- **Объект, путь и строка:**
  1. [article_feed.py](../../src/db/article_feed.py#L29-L30) (`Literal["ascending", "descending"]`) vs [schemas/articles.py](../../src/api/schemas/articles.py#L122-L123) (`Literal["descending", "ascending"]`, дубль с обратным порядком);
  2. [scheme/article_tag.py](../../src/db/scheme/article_tag.py#L25) vs [scheme/tag_relation.py](../../src/db/scheme/tag_relation.py#L29) (`String(64)` не связаны), и [scheme/user.py](../../src/db/scheme/user.py#L33) vs [scheme/user_name_history.py](../../src/db/scheme/user_name_history.py#L31) (`String(32)` не связаны; [schemas/base.py](../../src/api/schemas/base.py#L64-L70) читает длину только из одной таблицы);
  3. [decorators.py](../../src/api/decorators.py#L66-L74) vs [validation.py](../../src/api/validation.py#L303-L310) (дублируется 7-строчная проверка `max_content_length` / `RequestEntityTooLarge`).
- **Последствия:** риск тихой рассинхронизации при изменении длины колонки (вплоть до `DataError 500` при записи в `tag_relations`/`user_name_history`) или расширении сортировок/лимита тела.
- **Первопричина и причина пропуска:** ручное копирование литералов; `audit_prep.py` ловит только крупные AST-блоки, не константы и короткие хелперы.
- **Критерий устранения:** переиспользовать `SortColumn`/`SortDirection` из `src.db.article_feed` (учитывая контрактный порядок в OpenAPI/тестах), вынести общие константы длин в `src/db/scheme/base.py` (+ проверка равенства парных колонок в `test_scheme.py`), вынести проверку `413` в единый хелпер.
- **Проверка от повторения:** тест равенства парных колонок в `src/db/tests/test_scheme.py` и `make verify` / `make test`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-008` — `vulture` сканирует `src/` вместе с `src/**/tests/` и не игнорирует `@field_validator`
- **Пункт программы:** `A15.2`, `A13.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** автоматический контроль мёртвого prod-кода (`quality/quality_gate.py`, ADR `0010`, ADR `0019` §1.1.4).
- **Объект, путь и строка:** [quality_checks.py](../../quality/quality_checks.py#L194-L205), [pyproject.toml](../../pyproject.toml#L150-L159), [test_native_pydantic_validation.py](../../src/api/tests/test_native_pydantic_validation.py#L170-L172).
- **Сценарий и наблюдение (E1):** `vulture` запускается на `src` целиком, включая `src/**/tests/`. Из-за этого prod-функция, вызываемая только из unit-теста, считается живой (именно так в `0120` возник `AUD-017` с `comment.is_deleted`/`creation_date`, а в `0135` удалили сами функции, не исправив охват `vulture`). Кроме того, прогон `vulture --min-confidence 60` строго по prod-файлам `src/` + `start.py` дал `rc=3` (14 срабатываний, включая `_validate_input_invariants` и `_validate_plain_dict_unicode`), потому что `@field_validator` забыт в `pyproject.toml:152` `ignore_decorators`, и они проходили `make verify` только за счёт прямых ссылок в тесте `test_native_pydantic_validation.py:171-172`.
- **Последствия:** мёртвый prod-код с оставшимися unit-тестами невидим для Quality Gate.
- **Критерий устранения:** исключить `*/tests/*` и `conftest.py` из сканирования `vulture` в `collect_vulture_findings`, добавить `"@field_validator"` в `pyproject.toml` `ignore_decorators` и минимальный явный whitelist для полей Pydantic-ответов/атрибутов фреймворка.
- **Проверка от повторения:** unit-тест в `quality/tests/test_quality_scripts.py`: prod-функция, вызываемая только из `src/tests/test_*.py`, фиксируется `collect_vulture_findings`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-009` — Недостижимая и семантически неверная ветвь `too_long` при `is_list_item=True` в `src/api/validation.py`
- **Пункт программы:** `A15.3`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** контракт текстов валидации ([0011](../../decisions/0011-validation-422-and-pointer-detail.md), [0025](../../decisions/0025-native-pydantic-and-drop-options-schema.md)) и отсутствие ошибочных/недостижимых ветвей.
- **Объект, путь и строка:** [validation.py](../../src/api/validation.py#L189-L193).
- **Сценарий и наблюдение (E1 на Pydantic 2.14.4):** для `list[Annotated[str, Field(max_length=2)]]` Pydantic возвращает `type="string_too_long"` (обрабатывается выше на строке 187), никогда не `"too_long"`. При вложенном списке `list[Annotated[list[int], Field(max_length=2)]]` срабатывает `type="too_long"` + `is_list_item=True`, и строка 192 возвращает ложное `"items must be at most 2 characters"` вместо `"items must contain at most 2 items"`.
- **Последствия:** скрытый дефект сообщений валидации при появлении вложенных списков (например, в схемах блочного редактора/черновиков).
- **Первопричина и причина пропуска:** ошибочное предположение при переносе в `0090`, не покрыто тестами на вложенный список.
- **Критерий устранения:** исправить сообщение ветки `too_long` при `is_list_item=True` на `"items must contain at most {max_len} items"`.
- **Проверка от повторения:** unit-тест в `src/api/tests/test_native_pydantic_validation.py` с моделью `list[Annotated[list[int], Field(max_length=2)]]`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-010` — Недостижимые ветви валидации в `make_not_blank_validator` и `text_rules.is_blank`
- **Пункт программы:** `A15.3`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** простота и отсутствие мёртвых ветвей в конвейере валидации (`A15.3`).
- **Объект, путь и строка:** [schemas/base.py](../../src/api/schemas/base.py#L113-L114) (`make_not_blank_validator._validate`), [text_rules.py](../../src/api/text_rules.py#L152-L155) (`is_blank`).
- **Сценарий и наблюдение (E1/E2):**
  1. `_StrictInputModel._validate_input_invariants` (`@field_validator("*", mode="before")`, строка 290) в Pydantic 2.14 всегда выполняется до полевого `BeforeValidator` и уже отклоняет невалидный UTF-8/NUL. Все модели с `make_not_blank_validator` наследуют `_StrictInputModel` → строки 113–114 недостижимы.
  2. Единственный вызывающий `is_blank` во всём репозитории — `schemas/base.py:117`, где на строке 111 уже отсечены все не-`str` → ветви `isinstance(value, dict)` и `not isinstance(value, str)` в `text_rules.py:152-155` мёртвые.
- **Последствия:** искажает понимание реального порядка проверок валидации при развитии схем.
- **Первопричина и причина пропуска:** остатки рефакторинга `0090`/`0102` после переноса проверок в `_StrictInputModel` и `make_json_object_validator`.
- **Критерий устранения:** сузить `is_blank(value: str) -> bool` до `str` и убрать недостижимый дубль `is_valid_text` из `make_not_blank_validator` (либо явно выделить/протестировать автономное использование вне `_StrictInputModel`).
- **Проверка от повторения:** прогон `src/api/tests/test_native_pydantic_validation.py`, `test_base_invariants.py`, `make verify`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-011` — Кластер недостижимых проверок `status.is_error` и ошибочные докстринги `NotFound` в `backend.delete_user` / `backend.change_password`
- **Пункт программы:** `A15.3`, `A15.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** точность внутренних контрактов (докстрингов) и отсутствие фиктивной обработки ошибок (`A15.3`, `A15.1`).
- **Объект, путь и строка:**
  - [backend.py](../../src/backend.py#L253-L263) (`delete_user`), [backend.py](../../src/backend.py#L419-L429) (`change_password`), [backend.py](../../src/backend.py#L116-L131) (`get_article`), [backend.py](../../src/backend.py#L291-L292,L395-L396) (`login`, `change_email`);
  - [routes/articles.py](../../src/api/routes/articles.py#L255-L259) (`feed_get` всегда возвращает `Status.ok()` и `dict`, не `None`/ошибку);
  - [errors.py](../../src/api/errors.py#L67-L69) (дубль `if status.error_type is None:` после `problem_details(status)`, который уже бросает идентичный `ValueError`).
- **Сценарий и наблюдение (E2):** `delete_user:253` и `change_password:419` документируют возврат `NotFound — пользователь не найден`, хотя фактически при отсутствующем/удалённом пользователе `user.check_password` возвращает `(Status.ok(), False)` и наружу всегда уходит `Forbidden ("Incorrect password")` (в `change_email:390` докстринг уже исправлен). В `get_article` 3 из 4 проверок `status.is_error` никогда не срабатывают (`check_exists=False`).
- **Последствия:** неверный контракт в докстрингах `backend.py` вводит в заблуждение при расширении операций аккаунта; 10 недостижимых веток маскируют реальные точки отказа.
- **Критерий устранения:** исправить докстринги `delete_user`/`change_password` по образцу `change_email`, убрать дублирующую проверку в `errors.py:68-69` и упростить всегда-успешные возвраты/ветки там, где это не ломает единый интерфейс `Status`.
- **Проверка от повторения:** `make verify` + `make test`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-012` — CORS preflight-тесты не проверяют `Access-Control-Allow-Headers` (`Authorization`), а `assert_preflight_allows` не проверяет статус, `Origin` и пустое тело
- **Пункт программы:** `A12.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** `AGENTS.md` п. 6 (запрет «мягких» ассертов — проверять точный статус и заголовки), ADR `0025` (стандартный preflight: статус `200`, пустое тело, заголовки CORS).
- **Объект, путь и строка:** [tests/helpers.py](../../tests/helpers.py#L217-L237) (`assert_preflight_allows`), [tests/routes/test_cors.py](../../tests/routes/test_cors.py#L25-L39), [src/api/tests/test_cors.py](../../src/api/tests/test_cors.py#L113-L129).
- **Сценарий и конкретная поломка (E2):** все три проверки посылают `Access-Control-Request-Headers: Authorization`, но ни одна не проверяет `Access-Control-Allow-Headers` в ответе. Если в `src/api/shared.py:130` ограничить `allow_headers=["Content-Type"]`, все кросс-доменные авторизованные запросы браузера сломаются, а все unit- и e2e-тесты CORS останутся зелёными. Кроме того, `assert_preflight_allows` проверяет только наличие метода в `Access-Control-Allow-Methods` без проверки `status_code in (200, 204)`, `content == b""` и `Access-Control-Allow-Origin`.
- **Аналогичные места:** `tests/routes/test_cors.py:52-61` для запрещённого origin на `OPTIONS`.
- **Критерий устранения:** проверять `status_code in (200, 204)`, пустое тело `b""`, точный `Access-Control-Allow-Origin`, `Access-Control-Allow-Methods` и наличие `Authorization` (регистронезависимо) в `Access-Control-Allow-Headers`.
- **Проверка от повторения:** Red-фаза: временная подстановка `allow_headers=["Content-Type"]` в `configure_cors` должна ронять оба `test_cors.py`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-013` — Мягкие ассерты в 4 e2e-файлах чтения ресурсов и фильтров ленты
- **Пункт программы:** `A12.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** `AGENTS.md` п. 6 (проверять точную структуру тела, значения и `errors`, а не только статус `200` или частичное наличие ключей).
- **Объект, путь и строка:**
  - [test_users_me.py](../../tests/routes/test_users_me.py#L33-L53) (запрошено 7 полей, `blocked_tags` не проверяется вообще, проверяется только `in answer.json()` без значений и без запрета лишних/приватных полей);
  - [test_articles_item.py](../../tests/routes/test_articles_item.py#L62) (для гостя проверяется только `assert_ok(...)`, т.е. HTTP `200` без тела);
  - [test_articles_data.py](../../tests/routes/test_articles_data.py#L75-L82) (для гостя проверяется только наличие ключей, без `is_liked is False`/`is_disliked is False` и без запрета лишних полей — в отличие от `test_comments_data.py:66-71`);
  - [test_articles_feed.py](../../tests/routes/test_articles_feed.py#L110-L116,L203-L224) (`any(err["pointer"] == ...)` без проверки точного `errors` с `detail`).
- **Последствия:** утечка лишнего поля в `GET /users/me`, `is_liked: true` для гостя в `GET /articles/{id}` / `/data` или порча текста `detail` в `GET /articles` пройдут эти тесты зелёными.
- **Критерий устранения:** сверять точный набор ключей (`set(data) == set(expected)`), значения (вкл. `is_liked is False`, `is_disliked is False` для гостя) и точный список `errors` (`pointer` + `detail`).
- **Проверка от повторения:** изменение флага гостя / добавление лишнего поля / изменение `detail` должно ронять соответствующий тест.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-014` — `test_init_db_schema_creates_tables_idempotently` вызывает `drop_all(db_engine)` без `try/finally: reset_test_schema`
- **Пункт программы:** `A12.3`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** изоляция unit-тестов на общем `db_engine` (`scope="session"`, [src/conftest.py](../../src/conftest.py#L25)) и защита DDL через `reset_test_schema` ([db_guard.py](../../src/tests/db_guard.py#L390-L405)).
- **Объект, путь и строка:** [test_init_db.py](../../src/db/tests/test_init_db.py#L24-L35).
- **Сценарий и наблюдение (E2):** тест вызывает `scheme.Base.metadata.drop_all(db_engine)` напрямую без `try/finally: reset_test_schema(db_engine)`. (Рабочая БД защищена самой фикстурой `db_engine`, но при сбое `init_db_schema` все последующие unit-тесты в этой сессии каскадно упадут с `Table doesn't exist`, маскируя первопричину.)
- **Аналогичные места:** `test_canonical_reaction_types.py` и `test_canonical_relation_types.py` уже корректно оборачивают DDL в `try/finally: reset_test_schema(db_engine)`.
- **Критерий устранения:** вызывать `assert_safe_test_engine(db_engine)` перед `drop_all` и гарантированно восстанавливать схему через `try/finally: reset_test_schema(db_engine)`.
- **Проверка от повторения:** тест/проверка, что сбой между `drop_all` и завершением теста оставляет все таблицы схемы на месте для следующего теста.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-015` — Режим `quality/guard.py --base <ref>` полностью игнорирует staged-only изменения (`--cached` / `:path`)
- **Пункт программы:** `A13.3` (и `A13.2`)
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** `AGENTS.md` п. 5 (единая защита конфигов, правил и тестов в working tree и git-индексе).
- **Объект, путь и строка:** [guard_git.py](../../quality/guard_git.py#L68-L78,L103), [guard.py](../../quality/guard.py#L113-L118), [guard_checks.py](../../quality/guard_checks.py#L165-L169).
- **Сценарий и воспроизведение (E1 во временном git-репо):** правка `server/pyproject.toml` → `git add server/pyproject.toml` → `git restore --worktree --source=HEAD server/pyproject.toml` (`git status: MM server/pyproject.toml`).
  - `find_guard_violations(root, "server/", None)` → `['Затронут защищённый файл (M): pyproject.toml']`;
  - `find_guard_violations(root, "server/", "HEAD")` → **`[]`** (пропуск!).
- **Последствия:** при запуске `verify.sh --base <ref>` / `guard.py --base <ref>` любые staged-only правки защищённых файлов, `# noqa`, `skip` или моков проходят с кодом `0`. В штатном `make verify` (без `--base`) не проявляется.
- **Первопричина и причина пропуска:** `--cached` и чтение `:path` добавили только в ветку `base_ref is None`.
- **Критерий устранения:** в ветке `if base_ref:` выполнять обе проверки (`--cached base_ref` и `base_ref`) и читать `:path` в `read_candidate_sources` единообразно с `base_ref is None`.
- **Проверка от повторения:** unit-тест в `quality/tests/test_quality_scripts.py` для staged-only правок `pyproject.toml`, `# noqa` и `@pytest.mark.skip` с вызовом `find_guard_violations(..., "HEAD")`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-016` — `SKIP_OR_XFAIL_RE` в `quality/guard.py` пропускает `@unittest.skip*`/`expectedFailure` и многострочный `from pytest import (...)`
- **Пункт программы:** `A13.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **INCOMPLETE** *(от [0124](../done/0124-guard-module-pytest-marks.md) / `AUD-012`)*
- **Нарушенный инвариант и основание:** `AGENTS.md` п. 5 (запрет добавления `skip`/`xfail` под контролем `quality/guard.py`), с учётом границы [ADR 0019](../../decisions/0019-accepted-risks-and-open-backlog.md) §1.1.4 (без добавления новых отдельных AST-чекеров).
- **Объект, путь и строка:** [guard.py](../../quality/guard.py#L45-L50,L122-L127,L155-L160).
- **Сценарий и воспроизведение (E1 во временном git-репо):** новый тест `server/tests/routes/test_multi.py` с `@unittest.skip("x")` и стандартно отформатированным `black` многострочным `from pytest import (\n    skip,\n)` — `find_guard_violations(root, "server/", None)` возвращает **`[]`** (`0` нарушений). Обе формы нативно исполняются pytest как пропуск теста.
- **Последствия:** реальный обход запрета пропусков тестов обычным Python/unittest-синтаксисом и `black`-форматированием импортов.
- **Первопричина и причина пропуска:** в `0124` шаблон расширили только на `pytestmark` построчным regex; в регрессионном аудите `2026-12-21` ограничение упомянули как P3 целиком, хотя закрытие `@unittest.skip*`/`expectedFailure` (расширение regex) и многострочного `from pytest import` (через уже существующий `ast.parse` в `guard_checks.py` без нового отдельного чекера) не нарушает ADR `0019` §1.1.4.
- **Критерий устранения:** `guard.py` отклоняет `@unittest.skip` / `@unittest.skipIf` / `@unittest.skipUnless` / `@unittest.expectedFailure` (`from unittest import skip*`) и многострочный `from pytest import (\n skip|xfail|importorskip\n)` в новых, изменённых и включённых в `ALLOW_TEST_CHANGES_PATHS` тестах (в working tree и `--cached`).
- **Проверка от повторения:** параметризованный unit-тест в `quality/tests/test_quality_scripts.py` на все перечисленные формы.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-017` — `quality/guard_git.py::run_git` без `-c core.quotepath=false` ломает обработку не-ASCII путей
- **Пункт программы:** `A13.3`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E1** / **MISSED**
- **Нарушенный инвариант и основание:** корректный учёт всех изменённых и новых файлов в `quality/guard.py` (`A13.3`).
- **Объект, путь и строка:** [guard_git.py](../../quality/guard_git.py#L13-L26,L155-L185), [guard_checks.py](../../quality/guard_checks.py#L39-L46,L147).
- **Сценарий и воспроизведение (E1 во временном git-репо):** создан неотслеживаемый файл `server/tests/routes/test_тест.py` с `@pytest.mark.skip` и `# noqa`. Git возвращает восьмерично экранированный путь `"server/tests/routes/test_\321\202\320\265\321\201\321\202.py"`; `to_server_rel` лишь снимает кавычки, `target.is_file()` даёт `False`, и `find_guard_violations(root, "server/", None)` возвращает **`[]`**!
- **Последствия:** любые файлы с не-ASCII символами в имени молча выпадают из проверок моков, `skip`/`xfail` и `# noqa`/`# type: ignore`.
- **Первопричина и причина пропуска:** в `run_git` отсутствует `-c core.quotepath=false`; все тесты в `quality/tests/` использовали только ASCII-имена.
- **Критерий устранения:** передавать `["git", "-c", "core.quotepath=false", *args]` в `quality/guard_git.py::run_git`.
- **Проверка от повторения:** unit-тест в `quality/tests/test_quality_scripts.py` с кириллическим именем файла (untracked и staged) с `@pytest.mark.skip` и `# noqa`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-018` — Переопределение `OS_IMAGE` в `Makefile` игнорируется жёстким `FROM os_server:1.0` в `deployment/code_server.dockerfile`
- **Пункт программы:** `A14.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **INTRODUCED** *(коммит `33f379c`, `#131`)*
- **Нарушенный инвариант и основание:** контракт параметризации [Makefile](../../Makefile#L9-L10) для изолированных сборок и запусков.
- **Объект, путь и строка:** [Makefile](../../Makefile#L18,L29,L33,L57-L58,L100), [code_server.dockerfile](../../deployment/code_server.dockerfile#L4,L16,L42).
- **Сценарий и наблюдение (E2):** `make build-os OS_IMAGE=os_server:audit && make build-code OS_IMAGE=os_server:audit SERVER_IMAGE=code_server:audit` собирает `os_server:audit`, но `build-code` и `test-env` не передают `--build-arg OS_IMAGE=$(OS_IMAGE)`, а в `code_server.dockerfile` жёстко зашит `FROM os_server:1.0` во всех трёх stage.
- **Последствия:** без локального `os_server:1.0` изолированный запуск падает; при наличии старого `os_server:1.0` сборка молча использует старый базовый образ вместо свежесобранного `$(OS_IMAGE)`.
- **Первопричина и причина пропуска:** в `0131` добавили переменную `OS_IMAGE ?= os_server:1.0` в `Makefile`, но не прокинули её `ARG` в Dockerfile.
- **Аналогичные места:** `DB_IMAGE`, `SERVER_IMAGE`, `TEST_SERVER_IMAGE`, `SERVER_DOCKERFILE` используются напрямую корректно.
- **Критерий устранения:** добавить `ARG OS_IMAGE=os_server:1.0` и `FROM ${OS_IMAGE} AS ...` в `code_server.dockerfile` и `--build-arg OS_IMAGE=$(OS_IMAGE)` в `Makefile` (`build-code` и `test-env`).
- **Проверка от повторения:** изолированная сборка с нестандартным `OS_IMAGE` и проверкой базового слоя/отсутствием зависимости от `os_server:1.0`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-019` — Противоречие `decisions/0004-rest-api.md` с `decisions/0030-redact-error-response-logs.md` по логированию тела ошибок
- **Пункт программы:** `A16.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **INTRODUCED** *(коммит `5734bd3`, `#129`)*
- **Нарушенный инвариант и основание:** непротиворечивость принятых (`status: accepted`) ADR между собой и с кодом (`AGENTS.md` п. 8).
- **Объект, путь и строка:** [0004-rest-api.md](../../decisions/0004-rest-api.md#L17-L18,L133) vs [0030-redact-error-response-logs.md](../../decisions/0030-redact-error-response-logs.md#L17,L35-L38) и [decorators.py](../../src/api/decorators.py#L111-L141).
- **Сценарий и наблюдение (E2):** в шапке `0004:17-18` перечислены все уточняющие ADR (`0011`, `0025`, `0024`, `0027`, `0028`, `0029`), но `0030` отсутствует, а в строке `133` остаётся прямое утверждение *«У ошибок тело пишется для разбора»*, противоречащее действующему запрету `0030` (логируются только статические `error_type` и `error_title`).
- **Первопричина и причина пропуска:** при принятии `0030` в `0129` пометили `0022` как `superseded`, но пропустили прямое утверждение в `0004`.
- **Критерий устранения:** добавить ссылку на `0030` в шапку `0004:17-18` и уточнить строку `133` (отменено в `0030`, пишутся только `type` и `title`).
- **Проверка от повторения:** `grep` по `0004` и `decisions/` при изменении политики логирования.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-020` — `decisions/0031` (и `0025`) описывают удалённый параметр `indexes` как действующий контракт + битая ссылка на тикет `0141`
- **Пункт программы:** `A16.1`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **INTRODUCED** *(коммит `e6d9374`, `#141`)*
- **Нарушенный инвариант и основание:** актуальность принятых ADR (`scope: [backend, frontend]`) относительно `openapi.json` и `AGENTS.md` п. 8, 10.
- **Объект, путь и строка:** [0031-list-item-json-pointer-index.md](../../decisions/0031-list-item-json-pointer-index.md#L17-L18,L27,L38), [0025-native-pydantic-and-drop-options-schema.md](../../decisions/0025-native-pydantic-and-drop-options-schema.md#L33,L38) vs [0028-articles-feed-filters-and-cursor-pagination.md](../../decisions/0028-articles-feed-filters-and-cursor-pagination.md#L29) и `server/openapi.json`.
- **Сценарий и наблюдение (E2):** параметр `indexes` удалён в `0028` (0 вхождений в prod-схемах и `openapi.json`), однако `0031` (от `2026-12-21`) перечисляет `indexes`, `/indexes/0` и `/indexes` как действующие поля контракта в «Правиле для агента» и «Последствиях» для клиента, а `0025:33,38` (обновлённый `2026-12-21`) повторяет то же без пометки об удалении. В `0031:27` также указан несуществующий путь `` `server/issues/0141-verify-tag-whitespace-contract.md` `` (файл перенесён в `issues/done/`).
- **Первопричина и причина пропуска:** копирование старых примеров из `0025` и забытый путь тикета при закрытии `0141`.
- **Критерий устранения:** убрать `indexes` из актуальных списков `0031:17-18,38` (оставив действующие поля), в `0025:33,38` пометить как исторический пример до `0028`, в `0031:27` исправить путь на `server/issues/done/0141-verify-tag-whitespace-contract.md`.
- **Проверка от повторения:** сверка параметров в ADR с `openapi.json` и проверка путей тикетов при переносе в `issues/done/`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-021` — Команды выборочного e2e-запуска `pytest tests` и обновления кода в `docs/dev-commands.md` падают после `make test-env` / `make test-unit`
- **Пункт программы:** `A16.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** воспроизводимость документированных команд из заявленного каталога `server/` (`A16.2`).
- **Объект, путь и строка:** [dev-commands.md](../../docs/dev-commands.md#L34-L41), [dailytelefrog-backend/SKILL.md](../../.agents/skills/dailytelefrog-backend/SKILL.md#L100), [code_server.dockerfile](../../deployment/code_server.dockerfile#L42-L52), [Makefile](../../Makefile#L95-L134).
- **Сценарий и наблюдение (E2):** `make test-env` («Поднять чистые контейнеры с MySQL и кодом сервера для тестов») и stage `test` в `code_server.dockerfile` не копируют `./tests` в контейнер — `docker cp ./tests` выполняется только в `make test` (`Makefile:131`). Поэтому 4 из 5 команд выборочного `pytest tests` в `docs/dev-commands.md:36-39` падают с `file or directory not found: tests` после `make test-env`/`make test-unit`, а в `dev-commands.md:40` указан только `docker cp ./src/.` без `./tests/.`.
- **Первопричина и причина пропуска:** копирование `./tests` оставили в рецепте `make test`, а в `0120` проверялись пути `.venv`, но не последовательность `make test-env` → выборочный `pytest tests`.
- **Критерий устранения:** перенести `docker cp ./tests $(TEST_SERVER_CONTAINER):/app/tests` в `make test-env` (или явно документировать предусловие) и добавить `docker cp ./tests/. server-test:/app/tests/` в `docs/dev-commands.md:40`.
- **Проверка от повторения:** `make test-env && docker exec -w /app server-test python3 -m pytest tests --collect-only -q` завершается с кодом `0`.
- **Решение и связанная задача:** **BACKLOG**.

#### `AUD-20261221-0456784-022` — Устаревшие и противоречащие схеме примеры типов колонок (`Text`) и `create_all` в `dailytelefrog-db-schema/SKILL.md`
- **Пункт программы:** `A16.2`
- **Приоритет / Доказательность / Происхождение:** **P2** / **E2** / **MISSED**
- **Нарушенный инвариант и основание:** актуальность инструкций агента (`AGENTS.md` п. 8, [0007-input-rules.md](../../decisions/0007-input-rules.md), `src/db/scheme/*.py`) — критично перед проектированием таблиц черновиков (`0005`) и сообществ (`0003`).
- **Объект, путь и строка:** [dailytelefrog-db-schema/SKILL.md](../../.agents/skills/dailytelefrog-db-schema/SKILL.md#L14,L39) vs [scheme/article.py](../../src/db/scheme/article.py#L37) (`MEDIUMTEXT`), [scheme/user.py](../../src/db/scheme/user.py#L55) (`String(256)`), [scheme/comment.py](../../src/db/scheme/comment.py#L42) (`String(512)`), [scheme/article_preview.py](../../src/db/scheme/article_preview.py#L25) (`Text`), [db_guard.py](../../src/tests/db_guard.py#L402-L404), [init_db.py](../../src/db/init_db.py#L45).
- **Сценарий и наблюдение (E2):** `SKILL.md:39` утверждает: *«`Text` используется для длинного текста без явного предела: тексты статей, описания, комментарии»*. На деле ни одна из трёх колонок не использует `Text` (`Article.body` = `MEDIUMTEXT` до 16 МБ, `User.description` = `String(256)`, `Comment.text` = `String(512)`), а единственная `Text`-колонка (`ArticlePreview.preview_content`) имеет жёсткий лимит 65 535 байт (`TEXT_MAX_BYTES`). В строке `14` указан `create_all` в `tests/conftest.py` вместо `src/db/init_db.py` и `src/tests/db_guard.py::reset_test_schema`.
- **Последствия:** прямой риск выбрать `Text` (64 КБ) вместо `MEDIUMTEXT` для черновиков статей или забыть `x-max-bytes` в схемах API.
- **Первопричина и причина пропуска:** в `0142` обновляли только раздел 8 этого же скилла (индексы), не затронув разделы 1 и 4.
- **Критерий устранения:** актуализировать разделы 1 и 4 в `dailytelefrog-db-schema/SKILL.md` (`String(n)` vs `Text` 65 535 Б vs `MEDIUMTEXT` 16 777 215 Б; ссылки на `init_db.py` и `reset_test_schema`).
- **Проверка от повторения:** сверка примеров скилла с `src/db/scheme/*.py` и `src/api/schemas/base.py`.
- **Решение и связанная задача:** **BACKLOG**.

---

## 6. Проверка гипотез (`E3`) и опровергнутые кандидаты

**Открытых гипотез уровня `E3` не осталось (`0`).** Обе выдвинутые в ходе БД-аудита гипотезы проверены координатором через E1 `EXPLAIN ANALYZE` в MySQL `8.4.13` и **опровергнуты**:

1. **`DB-H1` (опровергнуто, E1):** предположение о `Using temporary` / полном скане в `article.previews_by_ids` (`comments_count`) и `comment.from_article`. На реалистичной выборке (500 статей, 5 000 комментариев, `previews_by_ids` для 20 статей — `Q3-realistic`) MySQL выполняет `type=range` (`rows=200`, `0.434 мс`) без `Using temporary`/`Using filesort`; в `comment.from_article` (`Q4-active`) — `type=ref` на `comments` и `Nested loop inner join` без временных таблиц (`0.072 мс`). Незначительное отсутствие `Using index` по `is_deleted` переведено в P3.
2. **`DB-H2` (опровергнуто, E1):** проверка 5 сложных комбинаций фильтров ленты (`Q5a`–`Q7`):
   - `exclude_tags` популярного тега (`Q5a`): `Materialize with deduplication` (300 строк, `0.145 мс`) + `Nested loop antijoin` с ранней остановкой на 41 строке (`0.358 мс`);
   - `include_nonsub=false` с `OR` авторы+теги (`Q5b`): подзапрос по тегам выполняется ровно 1 раз (`Select #4`, `0.032 мс`), а не как зависимый (`0.842 мс`);
   - `creation_date` + `BETWEEN(lower_rating, upper_rating)` (`Q6a`): скалярный подзапрос выполняется ровно 1 раз на строку (`loops=21`, `0.16 мс`);
   - `sort_column=rating` + `lower_date` + курсор (`Q6b`): `Covering index range scan` строго по окну дат (280 строк), без `derived_merge`, 1 проход `article_reactions` (`1.03 мс`);
   - 30 уникальных `include_tags` (`Q7`): 30 `Single-row covering index lookup` (`2.62 мс`).

Дополнительно в 6 независимых группах проверены и **опровергнуты 60 кандидатных гипотез** (API — 11, Безопасность — 10, БД — 12, Архитектура — 10, Тестирование/QA — 9, Инфраструктура/Документация — 8), включая: отсутствие HTML-500 вне `@safe_api`, лимит глубины JSON 64/2000, приоритет `413 > 400 > 422`, обход `%00`/`%ed%a0%80`, утечки в логах, дедлоки `login×login` и `login(email)×change_email`, identity-map гонку `PATCH /users/me`, `NULL`-ловушку `NOT IN`, N+1 SQL при `limit=50` и 50 комментариях, утечку `Article.body` вне `GET /articles/{id}`, рекурсию в дереве комментариев, утечку `after_request`-хуков CORS и `event.listen`/потоков, лишние пакеты/тесты в prod-образе, и др. Итого **62 опровергнутых кандидата/гипотезы**.

---

## 7. Обязательный план устранения (`P0`–`P2`)

По отдельному поручению пользователя по этому плану оформлены 20 задач ([0149](../0149-avoid-article-read-reserialization.md)–[0168](../done/0168-align-db-schema-skill-column-types.md)) и добавлены в [ROADMAP.md](../ROADMAP.md). После закрытия блока исправлений следующий контроль — **регрессионный аудит** по [.agents/prompts/regression-audit.md](../../.agents/prompts/regression-audit.md).

### Этап 1. Блокер (обязательно ДО перехода к продуктовой фиче `0086`)

| № | Задача | AUD | Приоритет | Зависимости | Область и границы | Инвариант и проверяемые AC | Аналогичные пути и способ регрессии |
|---|---|---|---|---|---|---|---|
| 1 | [0149](../0149-avoid-article-read-reserialization.md) | `AUD-20261221-0456784-001` | **P1** | — | Устранить 5-проходную пересериализацию `Article.body` и `preview_content` на чтении (`src/backend.py`, `src/db/article.py`, `src/api/routes/articles_item.py`, `articles.py`, `articles_data.py`) | **Инвариант:** `A10.3` / симметрия `0025` без изменения OpenAPI-контракта. **AC-01:** `GET /articles/{id}` отдаёт `body` и `preview` без `json.loads` → `JsonValue` `model_validate` → `json.dumps` (15 МБ ≤ 150 мс / ≤ 3× RAM). **AC-02:** `GET /articles` отдаёт 50 `preview_content` без рекурсивной валидации `JsonValue`. **AC-03:** все остальные поля ответа строго валидируются Pydantic, повреждённый JSON в БД не даёт невалидный HTTP JSON | Проверить `GET /articles/{id}/data` (`preview`). Регрессия: unit-тест подсчёта `json.loads`/`json.dumps` (по образцу `test_article_serialization.py`) + бенчмарк `B1`/`B2` + `make verify` + `make test` |

### Этап 2. Обязательный долг P2 (допускает параллельную разработку `0086`+ после закрытия `0149`)

*(Связанные с ближайшей фичей `0086` вынесены первыми.)*

| № | Задача | AUD | Приоритет | Зависимости | Область и границы | Инвариант и проверяемые AC | Аналогичные пути и способ регрессии |
|---|---|---|---|---|---|---|---|
| 2 | [0150](../0150-author-feed-composite-index.md) | `AUD-20261221-0456784-002` | **P2** | — | Расширить индекс `articles(author_username, is_deleted)` до `(author_username, is_deleted, creation_date, id)` (`scheme/article.py`, `test_scheme.py`, `test_article_feed.py`, ADR `0002`, `SKILL.md`) | **Инвариант:** ADR `0002`/`0028` (keyset без `Using filesort`). **AC-01:** `EXPLAIN ANALYZE` для `include_authors=[single]` на 1-й и курсорной страницах: `type=range`, без `Using filesort`, `actual rows <= limit + 1`. **AC-02:** `user.get_rating` сохраняет `Using index` по `articles` | Проверить оба направления сортировки (`ascending`/`descending`). Регрессия: `EXPLAIN ANALYZE` в `test_article_feed.py` и `test_scheme.py` |
| 3 | [0151](../done/0151-comments-rating-composite-index.md) | `AUD-20261221-0456784-003` | **P2** | — | Заменить одиночный индекс `comments(author_username)` на `(author_username, is_deleted, article_id)` (`scheme/comment.py`, `test_scheme.py`, ADR `0002`, `SKILL.md`) | **Инвариант:** ADR `0002` (покрывающие индексы агрегации). **AC-01:** `EXPLAIN` для `user.get_rating` по `comments` показывает `ref=const,const` и `Using index`. **AC-02:** FK `comments.author_username` покрыт, одиночного индекса нет | Проверить все запросы по `Comment.author_username`. Регрессия: `test_explain_uses_composite_indexes` в `test_scheme.py` |
| 4 | [0152](../done/0152-strict-int-query-and-path-parsing.md) | `AUD-20261221-0456784-004` | **P2** | — | Ужесточить парсинг целых чисел в `parse_query_value` (`validation.py`) и `_Int32Converter` (`shared.py`) | **Инвариант:** строгий парсинг (`ARCH_INVARIANTS`, ADR `0025`). **AC-01:** query `1_0`, `" 10 "`, `"\t10\n"`, `"+10"`, `"0010"`, `"-0"`, `"١٠"`, `"１０"` дают `422 /errors/validation`. **AC-02:** path `/articles/١` и `/articles/001` дают `404` | Все 5 `int`-полей `ArticlesGetQuery` и все 12 `<int:*>` маршрутов. Регрессия: unit + e2e тесты границ чисел |
| 5 | [0153](../done/0153-comments-like-route-docstrings.md) | `AUD-20261221-0456784-005` | **P2** | — | Дополнить докстринги `api_comments_like_put` и `api_comments_like_delete` по ADR `0004` (`src/api/routes/comments_like.py`) | **Инвариант:** ADR `0004` п. 3. **AC-01:** обе функции содержат `Принимает`, `Отдает`, `Ошибки`, `Контракт` в соответствии с `registry.py` и `comments_dislike.py` | 35/35 остальных `api_*` проверены. Регрессия: AST-проверка секций + `make verify` |
| 6 | [0154](../done/0154-tighten-import-linter-contracts.md) | `AUD-20261221-0456784-006` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS`)* | Усилить контракты `import-linter` в `pyproject.toml` (запрет `src.api.routes -> src.db.scheme / sqlalchemy` и защита `src.db.scheme` от новых `src.db.*`) | **Инвариант:** `ARCH_INVARIANTS.md:7`. **AC-01:** импорт `sqlalchemy` или `src.db.scheme` в `src/api/routes/` роняет `import-linter`. **AC-02:** новый модуль `src/db/*.py` автоматически попадает под изоляцию `src.db.scheme` | Проверить также `src.api.{errors,decorators,registry,text_rules}`. Регрессия: unit-тест в `quality/tests/` + `make verify` |
| 7 | [0155](../done/0155-vulture-exclude-unit-tests.md) | `AUD-20261221-0456784-008` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS`)* | Исключить `src/**/tests/` и `conftest.py` из `vulture` (`quality/quality_checks.py`) и добавить `@field_validator` в `pyproject.toml` | **Инвариант:** `A15.2`/`A13.1`. **AC-01:** неиспользуемая в prod функция, вызванная только в `src/**/tests/`, ловится `collect_vulture_findings`. **AC-02:** `@field_validator` не требует фейковых вызовов из тестов | Проверить `quality/vulture_whitelist.py` на минимальность. Регрессия: unit-тест в `quality/tests/test_quality_scripts.py` |
| 8 | [0156](../done/0156-fix-guard-base-staged-and-quotepath.md) | `AUD-20261221-0456784-015`, `AUD-20261221-0456784-017` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS`)* | Исправить `quality/guard_git.py` / `guard.py` / `guard_checks.py`: учёт `--cached`/`:path` в режиме `--base <ref>` и `-c core.quotepath=false` в `run_git` | **Инвариант:** `AGENTS.md` п. 5, `A13.3`. **AC-01 (`015`):** staged-only правка защищённого файла/`# noqa`/`skip` блокируется при `--base HEAD`. **AC-02 (`017`):** untracked/staged файл с кириллическим именем и `skip`/`# noqa` блокируется | Проверить все вызовы `run_git`, `collect_diff_cmds`, `read_candidate_sources`, `inspect_test_diff`, `check_diff_suppressions`. Регрессия: тесты в `quality/tests/test_quality_scripts.py` |
| 9 | [0157](../done/0157-guard-unittest-and-multiline-skips.md) | `AUD-20261221-0456784-016` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS`)* | Закрыть `@unittest.skip*`/`expectedFailure` и многострочный `from pytest import (...)` в `quality/guard.py` / `guard_checks.py` без нового отдельного AST-чекера | **Инвариант:** `AGENTS.md` п. 5 + ADR `0019` §1.1.4. **AC-01:** `@unittest.skip`/`skipIf`/`skipUnless`/`expectedFailure` и многострочный `from pytest import (\n skip\n)` блокируются в новых, изменённых и white-listed тестах (working tree + `--cached`). **AC-02:** обычные маркеры и `unittest.TestCase` без skip проходят | Проверить все 3 тестовых каталога и `conftest.py`. Регрессия: тесты в `quality/tests/test_quality_scripts.py` |
| 10 | [0158](../done/0158-wire-os-image-build-arg.md) | `AUD-20261221-0456784-018` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS` для `Makefile`)* | Передавать `OS_IMAGE` через `ARG OS_IMAGE=os_server:1.0` и `--build-arg OS_IMAGE=$(OS_IMAGE)` (`deployment/code_server.dockerfile`, `Makefile`) | **Инвариант:** контракт параметризации `Makefile` (`A14.1`). **AC-01:** `make build-os OS_IMAGE=os_server:tmp && make build-code OS_IMAGE=os_server:tmp SERVER_IMAGE=code_server:tmp` использует `os_server:tmp` во всех stage | Проверить оба места сборки (`build-code` и `test-env`). Регрессия: изолированная сборка с нестандартным `OS_IMAGE` |
| 11 | [0159](../done/0159-deduplicate-sort-lengths-and-413.md) | `AUD-20261221-0456784-007` | **P2** | — | Устранить дубли `SortColumn`/`SortDirection`, парных длин колонок БД (`tag_name`/`nickname`) и проверки `413` (`scheme/base.py`, `schemas/articles.py`, `decorators.py`, `validation.py`, `test_scheme.py`) | **Инвариант:** единый источник правды. **AC-01:** `SortColumn`/`SortDirection` определены в одном месте. **AC-02:** длины `ArticleTag.tag_name == TagRelation.tag_name` и `User.nickname == UserNameHistory.old_name` делят константу и проверяются тестом. **AC-03:** проверка `413` вынесена в общий хелпер | Сверить `openapi.json` (не менять порядок enum без согласования). Регрессия: `make verify` + `make test` |
| 12 | [0160](../done/0160-fix-nested-list-too-long-message.md) | `AUD-20261221-0456784-009` | **P2** | — | Исправить ветвь `too_long` при `is_list_item=True` в `src/api/validation.py:191-192` | **Инвариант:** ADR `0011`/`0025`. **AC-01:** для `list[Annotated[list[int], Field(max_length=2)]]` возвращается `"items must contain at most 2 items"` | Проверить `string_too_long` / `too_short` на вложенных списках. Регрессия: unit-тест в `test_native_pydantic_validation.py` |
| 13 | [0161](../done/0161-cleanup-dead-validation-branches.md) | `AUD-20261221-0456784-010` | **P2** | — | Удалить недостижимые ветви в `make_not_blank_validator` (`schemas/base.py:113-114`) и `text_rules.is_blank` (`text_rules.py:152-155`) | **Инвариант:** отсутствие мёртвых ветвей валидации (`A15.3`). **AC-01:** `is_blank` принимает только `str`. **AC-02:** порядок и тексты всех ошибок валидации сохранены | Проверить все вызовы `is_blank` и `make_not_blank_validator`. Регрессия: `make verify` + `make test` |
| 14 | [0162](../done/0162-sync-backend-docstrings-and-dead-status.md) | `AUD-20261221-0456784-011` | **P2** | — | Синхронизировать докстринги `delete_user`/`change_password` и убрать недостижимые проверки `status.is_error` / дубль `errors.py:68-69` (`backend.py`, `routes/articles.py`, `errors.py`) | **Инвариант:** точность внутренних контрактов (`A15.1`/`A15.3`). **AC-01:** докстринги `delete_user` и `change_password` отражают реальный `Forbidden`. **AC-02:** удалены дубль в `errors.py` и мёртвые ветви | Проверить все публичные функции `backend.py`. Регрессия: `make verify` + `make test` |
| 15 | [0163](../done/0163-strengthen-cors-preflight-assertions.md) | `AUD-20261221-0456784-012` | **P2** | — *(согласовать `ALLOW_TEST_CHANGES_PATHS`)* | Усилить CORS preflight-ассерты в `tests/helpers.py`, `tests/routes/test_cors.py` и `src/api/tests/test_cors.py` | **Инвариант:** `AGENTS.md` п. 6, ADR `0025`. **AC-01:** проверяются `status in (200, 204)`, `content == b""`, `ACAO`, `ACAM` и `Authorization` в `ACAH`. **AC-02:** сужение `allow_headers=["Content-Type"]` гарантированно роняет оба `test_cors.py` | Проверить также кейс запрещённого origin на `OPTIONS`. Регрессия: `make verify` + `make test` |
| 16 | [0164](../done/0164-strengthen-e2e-read-and-feed-assertions.md) | `AUD-20261221-0456784-013` | **P2** | — *(согласовать `ALLOW_TEST_CHANGES_PATHS`)* | Усилить мягкие ассерты в `test_users_me.py`, `test_articles_item.py`, `test_articles_data.py`, `test_articles_feed.py` | **Инвариант:** `AGENTS.md` п. 6. **AC-01:** точное множество ключей и значений в `test_users_me_get` (вкл. `blocked_tags`) и гостевых чтениях `articles_item`/`articles_data` (`is_liked/disliked is False`). **AC-02:** полная проверка `errors` (`pointer` + `detail`) в `test_articles_feed.py` | Сверить с `test_comments_data.py`/`test_comments_item.py`. Регрессия: `make test` |
| 17 | [0165](../done/0165-restore-schema-in-test-init-db.md) | `AUD-20261221-0456784-014` | **P2** | — *(согласовать `ALLOW_TEST_CHANGES_PATHS`)* | Обернуть `drop_all(db_engine)` в `test_init_db_schema_creates_tables_idempotently` в `assert_safe_test_engine` + `try/finally: reset_test_schema` (`src/db/tests/test_init_db.py`) | **Инвариант:** изоляция сессионного `db_engine` (`A12.3`). **AC-01:** при исключении внутри `init_db_schema` таблицы восстанавливаются до следующего теста | Аналоги `test_canonical_*_types.py` уже соответствуют. Регрессия: `make test-unit` |
| 18 | [0166](../done/0166-sync-adrs-0004-0025-0031.md) | `AUD-20261221-0456784-019`, `AUD-20261221-0456784-020` | **P2** | — | Синхронизировать принятые ADR `0004`, `0025`, `0031` (ссылка `0004` → `0030`, удаление устаревшего `indexes` из актуальных примеров `0031`/`0025`, исправление пути тикета `0141` в `0031`) | **Инвариант:** непротиворечивость ADR (`A16.1`). **AC-01 (`019`):** `0004` ссылается на `0030` и не утверждает логирование тела ошибок. **AC-02 (`020`):** `0031` не указывает `indexes` как действующее поле и ссылается на `server/issues/done/0141-...` | Проверить все ссылки в `decisions/`. Регрессия: `grep` по `indexes` и проверка ссылок |
| 19 | [0167](../done/0167-sync-test-env-and-dev-commands-e2e.md) | `AUD-20261221-0456784-021` | **P2** | — *(при правке `Makefile` — `ALLOW_PROTECTED_PATHS`)* | Синхронизировать `make test-env` и `docs/dev-commands.md:34-41` (`docker cp ./tests`) | **Инвариант:** воспроизводимость документированных команд (`A16.2`). **AC-01:** после `make test-env` команда `docker exec -w /app server-test python3 -m pytest tests --collect-only -q` завершается с кодом `0`, а в `dev-commands.md` указано обновление `./tests/.` | Проверить также `dailytelefrog-backend/SKILL.md:100`. Регрессия: запуск команды из `server/` |
| 20 | [0168](../done/0168-align-db-schema-skill-column-types.md) | `AUD-20261221-0456784-022` | **P2** | — *(согласовать `ALLOW_PROTECTED_PATHS` для `.agents/**`)* | Актуализировать разделы 1 и 4 в `.agents/skills/dailytelefrog-db-schema/SKILL.md` (`String(n)` vs `Text` 65 КБ vs `MEDIUMTEXT` 16 МБ; `init_db.py` и `reset_test_schema`) | **Инвариант:** актуальность инструкций проектирования БД (`A16.2`). **AC-01:** все примеры типов колонок и расположения `create_all` точно совпадают с `src/db/scheme/*.py`, `init_db.py` и `db_guard.py` | Проверить стыковку с `dailytelefrog-new-api-method/SKILL.md:70`. Регрессия: сверка с `src/db/scheme/` |

---

## 8. Метрики аудита

- **Открытые уникальные подтверждённые нарушения:** **`P0 = 0`**, **`P1 = 1`**, **`P2 = 21`** (всего **22** уникальных нарушения; `E1 = 10`, `E2 = 12`).
- **Покрытие программы `v1`:** **`48 / 48` (100%)** применимых пунктов полностью проверены с определённым статусом (**`31` `PASS`**, **`17` `FAIL`**, `0` `NOT CHECKED`, `0` `INCONCLUSIVE`, `0` `N/A`).
- **Доли происхождения (от 22 уникальных подтверждённых нарушений):**
  - `MISSED`: **`18 / 22` (81.8%)** (`001`–`015`, `017`, `021`, `022`; в `007` часть про `413` внесена в `0132`);
  - `INTRODUCED`: **`3 / 22` (13.6%)** (`018` в `#131`, `019` в `#129`, `020` в `#141`);
  - `INCOMPLETE`: **`1 / 22` (4.5%)** (`016` от `#124`);
  - `REGRESSION`: **`0 / 22` (0.0%)**.
- **Доля устранения (`VERIFIED` среди заявленных исправлений):** нет данных (режим полного аудита; в базовом регрессионном прогоне на том же `0456784` подтверждено `29 / 29` = `100%`, регрессий не выявлено).
- **Опровергнутые кандидаты и гипотезы:** **`62`** (включая 2 E3-гипотезы БД, опровергнутые через E1 `EXPLAIN ANALYZE`, и 60 проверенных и опровергнутых кандидатов по 6 группам).

---

## 9. Неблокирующие рекомендации (`P3`, без тикетов и записей в ROADMAP)

- **API/CORS (`A02.3`, `A03.3`, `A11.3`):** `CORS(...)` в `shared.py:132` не задаёт `expose_headers=["Location"]` и при одном origin в `CORS_ORIGINS` / запрещённом origin не выставляет `Vary: Origin`; у `requested_data` нет `min_length=1` для прямого `model_validate`; `request.path` в `log_request` логируется без экранирования `\r`/`\n` (`%0a`); `backend._collect_fields` / `update_user_info` при прямом Python-вызове молча пропускают неизвестные ключи.
- **БД (`A08.2`, `A08.3`):** `sql_mode` опирается на дефолт MySQL `8.4.13` и не задаётся явно на подключении; `access_tokens.token`/`refresh_tokens.token` наследуют `utf8mb4_0900_ai_ci` вместо `ascii_bin` (безопасно за счёт строчного SHA-256 hex); добавление `is_deleted` в хвост `ix_comments_article_id_creation_date_id` дало бы `Using index` для `comments_count`.
- **Безопасность/Архитектура (`A06.3`, `A15.3`):** в 5 POST-маршрутах `ResponseModel.model_validate` вызывается после `session.commit()` (сейчас поля статически безопасны); `_validate_input_invariants` (`schemas/base.py:290`) имеет `C901 = 15` (на границе порога).
- **Тесты и контроль качества (`A12.3`, `A13.1`, `A13.2`):** `tests/test_helpers_contract.py` (5 чистых unit-тестов) лежит под `autouse=True` фикстурой `server`; `deployment/scoped_env.py` захардкожен в `quality_checks.py` и отсутствует в `audit_prep.py` (`C901`); `vulture` не сканирует `tests/`; `check_mock_theater` не ловит `monkeypatch.setitem(sys.modules, ...)`.
- **Инфраструктура и документация (`A14.2`, `A16.2`):** в `make restart-server` `docker rm -f` идёт до валидации `.env` скриптом `scoped_env.py`; в `README.md:45` / `dev-commands.md:16` в команде локального Gunicorn нет `--no-control-socket`; строка статуса аудита в шапке `ROADMAP.md:5` ссылается на более ранний регрессионный прогон.
