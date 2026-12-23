# Регрессионный аудит сервера (`server/`)

**Вердикт:** **READY WITH DEBT** перед переходом к продуктовым фичам ([0086-public-user-profile-endpoint.md](../done/0086-public-user-profile-endpoint.md)).  
Блокеров нет: **P0 = 0, P1 = 0** (все 27 исходных находок `AUD-001`–`AUD-027` из аудита `0120` и пост-аудитный тикет `0146` подтверждены как `VERIFIED`). Выявлены **2 новых обязательных P2**, внесённых в diff после базы (`AUD-20261221-574fa5f-001` и `AUD-20261221-574fa5f-002`); по методике они не блокируют переход к `0086`, но остаются в обязательной очереди исправлений.

---

## Шапка проверки

- **Режим:** регрессионный аудит (strict read-only; файлы проекта не изменялись).
- **Дата:** `2026-12-21`
- **Версия программы:** `v1` ([audit-methodology.md](../../docs/audit-methodology.md), [audit-checklist.md](../../docs/audit-checklist.md)).
- **Цель следующего этапа:** переход к продуктовым фичам (`0086` — публичный профиль пользователя `GET /users/{username}`).
- **Исходный отчёт:** [0120-full-audit-v1-2026-12-14.md](../done/0120-full-audit-v1-2026-12-14.md).
- **Исходный (базовый) SHA:** `5027b69fdc77736dbbedf9a8f6167fdd0af7ac47`
- **Текущий (проверяемый) SHA:** `574fa5f2a3e8588c9c34124e79462b934833dc64` (`main`)
- **Согласованный набор исправлений:** 25 задач из плана аудита `0120` (`0121`–`0145`, закрывающие `AUD-001`–`AUD-027`) и пост-аудитная задача [0146-close-reject-log-findings.md](../done/0146-close-reject-log-findings.md) (закрытие замечаний `REJECT_LOG.md` по `0090`, `0128`, `0143` и усиление правил агента).
- **Незакоммиченные и неотслеживаемые изменения:** `git -C .. status --short -- server/ decisions/`, `git -C .. diff HEAD -- server/ decisions/`, `git -C .. ls-files --others --exclude-standard -- server/ decisions/` — пусто.
- **Объём diff (`base..HEAD` по `server/` и `decisions/`):** `150 files changed, 9959 insertions(+), 1261 deletions(-)` — полностью соответствует коммитам `4c21187`..`574fa5f` (`#120`, `#146` стандарта задач, `#121`–`#145`, `#146` разбора `REJECT_LOG`).
- **Окружение и выполненные команды:**
  - Python 3.12, MySQL 8.4.13 (`READ COMMITTED`), Docker (`mysql:1.0`, `code_server:test`).
  - `make verify` → **PASS** (`GUARD PASSED`, `77 passed in 22.86s`, `QUALITY GATE PASSED`: `black`, `ruff`, `mypy --strict` 153 + 10 файлов, `import-linter`, `vulture`, циклы, тесты маршрутов).
  - `make test TEST_LOGS_DIR=/tmp/reg-audit-test-logs` → **PASS** (`733 passed in 96.60s` unit + `155 passed in 720.67s` e2e, код выхода `0`; временный каталог `/tmp/reg-audit-test-logs` проверен и удалён).
  - Live-проверки в изолированном тестовом окружении: `docker inspect` переменных `db-test`/`server-test`, `make -n restart-server`, прямой `git diff` с `:(top)` из `server/`, и воспроизведение неканонического `relation_type = 'BLACKLIST'` в откаченной транзакции MySQL (`server-test`).
- **Ограничения:** prod-контейнер (`make run` / аварийная сборка `make restart-server`) на хосте не пересоздавался (порядок команд и изоляция окружения подтверждены по `Makefile`, `make -n restart-server`, `docker inspect` и 13 сквозным тестам [test_scoped_env.py](../../quality/tests/test_scoped_env.py)); в области `A16.1` проверялись только ADR, затронутые diff `0121`–`0146`, без полной ревизии всех 29 ADR.

---

## Проверка заявленных исправлений (`AUD-001`–`AUD-027` и `0146`)

| ID | Тикет | Исходная гарантия | Проверка и доказательство | Результат | Остаток |
|---|---|---|---|---|---|
| `AUD-001` (P0) | `0121` | Тестовые фикстуры не могут выполнить `drop_all` на рабочей БД | [db_guard.py](../../src/tests/db_guard.py#L216-L404), [src/conftest.py](../../src/conftest.py#L26-L113), [tests/conftest.py](../../tests/conftest.py#L82-L169): двойной fail-closed (`is_test_schema_name` + нормализация host/port/socket/schema с `MVP_DB_URL_PRODUCTION` + live `SELECT DATABASE()`) до любого `drop_all`; `dotenv_values` без утечки в `os.environ`. Все `drop_all` проверены. [test_db_guard.py](../../src/tests/test_db_guard.py), [test_db_guard_e2e.py](../../tests/routes/test_db_guard_e2e.py) — PASS в `make test`. | **VERIFIED** | Нет |
| `AUD-002` (P0) | `0122` | Отозванный токен не может выполнить `PATCH /users/me` в гонке с `logout`/`logout-all`/`change_password`/`delete` | [users_me.py](../../src/api/routes/users_me.py#L173-L187) → `require_auth(session, lock_user=True)` ([shared.py](../../src/api/shared.py#L219-L236)): `resolve_access_token` → `SELECT ... FROM users WHERE username = ? FOR UPDATE` ([rows.py](../../src/db/rows.py#L67-L86)) → повторный `resolve_access_token` под `READ COMMITTED`. Единый порядок блокировки по PK `users` со всеми Auth-операциями. Оба порядка (`revocation -> PATCH` и `PATCH -> revocation`) для всех 4 отзывов с ожиданием `%FOR UPDATE%` в processlist — `test_revocation_blocks_profile_patch`, `test_profile_patch_before_revocation` ([test_concurrency.py](../../tests/routes/test_concurrency.py#L873-L988)) — PASS. | **VERIFIED** | Нет |
| `AUD-003` (P0) | `0122` | Конкурентная смена `nickname` не теряет подтверждённое имя в `user_name_history` | `users` PK `FOR UPDATE` берётся до `_get_active_user` ([user.py](../../src/db/user.py#L456-L484)); свежий закоммиченный `nickname` фиксируется в `user_name_history` через `add_if_missing` (savepoint + MySQL `1062`). Оба порядка (`Alpha → Bravo → Charlie` и `Alpha → Charlie → Bravo`) с `%FOR UPDATE%` — `test_profile_patch_concurrent_nickname_history` ([test_concurrency.py](../../tests/routes/test_concurrency.py#L991-L1061)) — PASS. | **VERIFIED** | Нет |
| `AUD-004` (P1) | `0126` | В ответе API невозможны одновременные `is_liked=true` и `is_disliked=true` под `READ COMMITTED` | [backend.py](../../src/backend.py#L67-L97), [article.py](../../src/db/article.py#L264-L307), [comment.py](../../src/db/comment.py#L875-L916): парные флаги читаются одним `SELECT` (0 для гостя); проверены аналоги (`article.previews_by_ids`, `comment.from_article`, `comment.get`). Конкурентные тесты обоих направлений в [test_consistent_reads.py](../../src/tests/test_consistent_reads.py) — PASS. | **VERIFIED** | Нет |
| `AUD-005` (P1) | `0126` | Одна цель не попадает одновременно в подписки и блокировки под `READ COMMITTED` | [user.py](../../src/db/user.py#L1148-L1241) (`_get_relation_pair`, `get_user_relations`, `get_tag_relations`), [article.py](../../src/db/article.py#L803-L825), [article_feed.py](../../src/db/article_feed.py#L157-L194): 1 `SELECT` на таблицу связей, `blocked_*` передаются в `apply_exclude_filters` без повторного чтения. [test_consistent_reads.py](../../src/tests/test_consistent_reads.py) — PASS. | **VERIFIED** | Новый P2 `AUD-20261221-574fa5f-001` (Python-сравнение `relation_type` vs `utf8mb4_0900_ai_ci`) |
| `AUD-006` (P1) | `0127` | Удаление комментария между чтениями не подменяет автора комментария на «удалённого пользователя» | [comment.py](../../src/db/comment.py#L451-L500): загрузка авторов идёт пакетно по `users.username IN (...)` без повторного `JOIN comments`; аналоги `comment.get`, `previews_by_ids`, `user.preview` проверены. [test_comment_authors.py](../../src/tests/test_comment_authors.py) — PASS. | **VERIFIED** | Нет |
| `AUD-007` (P1) | `0128`, `0146` | Глубокая курсорная страница хронологической ленты использует range-скан индекса без материализации рейтинга | [article_feed.py](../../src/db/article_feed.py#L295-L410): дизъюнкция `_cursor_condition`, отсутствие `rated_articles` при `sort_column="creation_date"`. Усиленные тесты `EXPLAIN` (`type=range`, `key_len=13`) и `EXPLAIN ANALYZE` (без `Materialize`/`filesort`, `actual_rows <= 21`, `loops <= 21`, оба направления, заполненные `article_reactions`, `upper_rating`, tie-breaker) в [test_scheme.py](../../src/db/tests/test_scheme.py#L224-L260) и [test_article_feed.py](../../src/db/tests/test_article_feed.py#L328-L577) — PASS. | **VERIFIED** | Новый P2 `AUD-20261221-574fa5f-002` (устаревший предикат в ADR `0028`) |
| `AUD-008` (P1) | `0129` | Значения пользовательских полей (email и др.) из `detail`/`errors` не попадают в логи ошибок | [decorators.py](../../src/api/decorators.py#L110-L220) (`_summarize_error_response` логирует только статические `error_type` и `error_title`), [0030-redact-error-response-logs.md](../../decisions/0030-redact-error-response-logs.md). Других `logger.*` в `src/` нет. [test_decorators.py](../../src/api/tests/test_decorators.py#L178-L256), [test_logging.py](../../tests/routes/test_logging.py#L172-L246) — PASS. | **VERIFIED** | Нет |
| `AUD-009` (P1) | `0130` | `OpenAPI` отражает XOR-выбор ровно одного идентификатора (`username` или `email`) в `/auth/login` | [auth.py](../../src/api/schemas/auth.py#L24-L116), [openapi.json](../../openapi.json): `oneOf` + `not.required` без ложных `"default": ""`. Полная сверка 24 кейсов с JSON Schema 2020-12 и рантаймом в [test_openapi.py](../../src/api/tests/test_openapi.py#L811-L1007) — PASS. | **VERIFIED** | Нет |
| `AUD-010` (P1) | `0123` | Команда diff независимого ревью работает из `server/`, включает `decisions/` и новые файлы | [dailytelefrog-self-review/SKILL.md](../../.agents/skills/dailytelefrog-self-review/SKILL.md#L21-L71): pathspec `:(top)server/`, `:(top)decisions/`, `git ls-files --full-name --others`. Проверено живым запуском `git diff --stat ...` из `server/` — выдаёт и `decisions/*`, и `server/*`. | **VERIFIED** | Нет |
| `AUD-011` (P1) | `0125` | Строгий `mypy --strict` проверяет `tests/` в Quality Gate без ослаблений | [quality_checks.py](../../quality/quality_checks.py#L155-L158), [pyproject.toml](../../pyproject.toml#L45-L61). Прямой `mypy --no-incremental --cache-dir=/dev/null src start.py tests deployment/scoped_env.py` → `Success: no issues found in 153 source files`; `quality` → `10 source files`, `0` подавлений/`Any`. Тесты в [test_quality_scripts.py](../../quality/tests/test_quality_scripts.py#L1019-L1091) — PASS. | **VERIFIED** | Нет |
| `AUD-012` (P1) | `0124` | `guard.py` блокирует модульные маркеры пропуска `pytestmark` и иные `skip`/`xfail` | [guard.py](../../quality/guard.py#L44-L189) проверяет `pytestmark`, `mark.skip`/`skipif`/`xfail`, `pytest.skip`/`xfail`/`importorskip` до `ALLOW_TEST_CHANGES_PATHS`, включая новые и staged-only файлы. [test_quality_scripts.py](../../quality/tests/test_quality_scripts.py#L1138-L1324) — PASS. | **VERIFIED** | Нет (см. заметку P3 по границам regex в ADR `0019` §1.1.4) |
| `AUD-013` (P1) | `0131` | При ошибке сборки в `make restart-server` работающий контейнер сервера не останавливается | [Makefile](../../Makefile#L92-L99): `$(MAKE) build-code` выполняется до `@docker rm -f $(SERVER_CONTAINER)`, `$(RUN_SERVER)` и `$(WAIT_SERVER_HEALTH)`. Подтверждено через `make -n restart-server`. | **VERIFIED** | Нет |
| `AUD-014` (P2) | `0132` | Приоритет `413 > 400 > 422` при `Content-Length > MAX_CONTENT_LENGTH`, логирование `413` и отражение в OpenAPI | [decorators.py](../../src/api/decorators.py#L67-L83), [validation.py](../../src/api/validation.py#L300-L310), [openapi.py](../../src/api/openapi.py#L242-L250): проверено с `_ForbiddenReadStream` без чтения потока, на `GET /health` (`413 Problem Details`) и на всех 10 операциях с `requestBody` в OpenAPI. [test_decorators.py](../../src/api/tests/test_decorators.py#L424-L530), [test_logging.py](../../tests/routes/test_logging.py#L249-L346) — PASS. | **VERIFIED** | Нет (граница chunked без `Content-Length` в Werkzeug 3.1.9 зафиксирована в `0132`/ADR `0030`) |
| `AUD-015` (P2) | `0133` | Канонические `reaction_type` в `article_reactions` и `comment_reactions` и согласованность читателей | [article_reaction.py](../../src/db/scheme/article_reaction.py#L47-L56), [comment_reaction.py](../../src/db/scheme/comment_reaction.py#L41-L50): `utf8mb4_0900_bin` + классификация в SQL + [0026-unified-reaction-tables.md](../../decisions/0026-unified-reaction-tables.md). [test_canonical_reaction_types.py](../../src/db/tests/test_canonical_reaction_types.py) — PASS. | **VERIFIED** | Аналог на `user_relations`/`tag_relations` оформлен как `AUD-20261221-574fa5f-001` |
| `AUD-016` (P2) | `0134` | `audit_prep.py` рекурсивно учитывает `-r`/`--requirement` без ложных срабатываний | [audit_prep.py](../../quality/audit_prep.py#L38-L166): `deque` + `visited`, защита от циклов и `-c`/`--extra-index-url`. Проверено: все 4 `requirements*.txt` обойдены, `_collect_unused_requirements() == []`. [test_quality_scripts.py](../../quality/tests/test_quality_scripts.py#L1327-L1409) — PASS. | **VERIFIED** | Нет |
| `AUD-017` (P2) | `0135` | Удалены неиспользуемые `comment.is_deleted` и `comment.creation_date` | Удалены из [comment.py](../../src/db/comment.py); `grep` не находит ссылок; AST-проверка всех `src/db/*.py` подтверждает отсутствие неиспользуемых функций. Тесты переведены на `get_status_and_creation_date` ([test_comment.py](../../src/db/tests/test_comment.py#L761-L812), [test_query_efficiency.py](../../src/tests/test_query_efficiency.py#L446-L508)) — PASS. | **VERIFIED** | Нет |
| `AUD-018` (P2) | `0136` | `_run_ordered_race` освобождает замок и делает `join` запущенных потоков при ошибке ожидания | [test_concurrency.py](../../tests/routes/test_concurrency.py#L218-L337): `started_threads`, `RELEASE_LOCK` до `join`, общий бюджет `join_timeout_s`, `primary_exc.add_note(...)` без подмены причины. 3 негативных теста (`:1071-1229`) — PASS. | **VERIFIED** | Нет |
| `AUD-019` (P2) | `0137` | `_send_together` проверяет HTTP-статус каждой операции по индексу без `sorted(...)` | [test_concurrency.py](../../tests/routes/test_concurrency.py#L33-L98): индексный массив `codes[index]`, `_assert_single_winner` для однородных гонок, позиционная проверка в `test_auth_operations_different_users` (`:428-459`), 4 теста хелпера (`:1239-1332`) — PASS. | **VERIFIED** | Нет |
| `AUD-020` (P2) | `0138` | Глобальный `shared._engine` изолирован между тестами, пулы `db_engine` освобождаются в `finally` | [engine_isolation.py](../../src/api/tests/engine_isolation.py#L21-L50), перевод всех 4 тест-файлов и генераторы `db_engine` в `src/conftest.py` и `tests/conftest.py`. [test_engine_init.py](../../src/api/tests/test_engine_init.py#L85-L287) — PASS. | **VERIFIED** | Нет |
| `AUD-021` (P2) | `0139` | В `test_wsgi.py` нет SQLite-фолбэка, тесты работают на защищённой MySQL и восстанавливают состояние | [test_wsgi.py](../../src/api/tests/test_wsgi.py#L26-L280): `db_engine`, `SELECT 1`, `GET /health`, `OPTIONS /users` с `Origin` и `Access-Control-Request-Method`, негативные тесты отсутствия env, прямое восстановление CORS/logger/Engine. `grep sqlite` других фолбэков не выявил. PASS в `make test`. | **VERIFIED** | Нет |
| `AUD-022` (P2) | `0140` | Тест логирования 422 проверяет полный Problem Details и указатель поля | [test_logging.py](../../tests/routes/test_logging.py#L130-L169): `assert_error(..., "validation", STRUCTURE_ERROR)` + `errors == [{"pointer": "/limit", "detail": "must be int"}]` (и аналогично для `json_exact` `:310-320`). Голых `status_code == 422` в `tests/routes/` не осталось. PASS. | **VERIFIED** | Нет |
| `AUD-023` (P2) | `0141` | Ограничения пробелов в тегах проверяются контрактным хелпером по OpenAPI (`x-no-edge-whitespace`) | [text_rules.py](../../src/api/text_rules.py#L159-L170), [validation.py](../../src/api/validation.py#L124-L141), [openapi.json](../../openapi.json) (ровно 7 объявлений `x-no-edge-whitespace`), [helpers.py](../../tests/helpers.py#L377-L800), [0031-list-item-json-pointer-index.md](../../decisions/0031-list-item-json-pointer-index.md), [test_helpers_contract.py](../../tests/test_helpers_contract.py) — PASS. | **VERIFIED** | Нет |
| `AUD-024` (P2) | `0142` | Скилл `dailytelefrog-db-schema` согласован со схемой и ADR `0002` по индексам | [dailytelefrog-db-schema/SKILL.md](../../.agents/skills/dailytelefrog-db-schema/SKILL.md#L58-L64): 100% совпадение с моделями `src/db/scheme/`, `test_scheme.py` и ADR `0002`; противоречий в других документах нет. | **VERIFIED** | Нет |
| `AUD-025` (P2) | `0143`, `0146` | Каждый Docker-контейнер получает только переменные своей роли без передачи секретов в `argv` | [scoped_env.py](../../deployment/scoped_env.py#L1-L277), [Makefile](../../Makefile#L26-L115), [test_scoped_env.py](../../quality/tests/test_scoped_env.py) (13 PASS), включено в Quality Gate (`black`/`ruff`/`mypy`/`vulture`). Live `docker inspect`: `db-test` получил только `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_RANDOM_ROOT_PASSWORD`; `server-test` — только `MVP_DB_URL_TEST`, `MVP_PATH`. Защита `0121` сохранена. | **VERIFIED** | Нет |
| `AUD-026` (P2) | `0144` | При ошибке копирования результатов в `make test` сохраняются предыдущие логи и возвращается ненулевой код | [Makefile](../../Makefile#L131-L186): staging `mktemp -d`, откат, `exit $(( unit_code || e2e_code || copy_code ))`, синхронизированы `README.md`, `docs/dev-commands.md`, ADR `0010`. Live `make test TEST_LOGS_DIR=/tmp/reg-audit-test-logs` — успешно. | **VERIFIED** | Нет (известный `MINOR` двойного сбоя `mv` зафиксирован в `REJECT_LOG.md`) |
| `AUD-027` (P2) | `0145` | Путь локального виртуального окружения унифицирован на `.venv` | [README.md](../../README.md#L10-L11), [dev-commands.md](../../docs/dev-commands.md#L6-L7), [Makefile](../../Makefile#L189-L203), [verify.sh](../../quality/verify.sh#L9-L10). `grep` по документации/скиллам/ADR не находит старого локального пути `venv/`. | **VERIFIED** | Нет |
| *(пост-аудит)* | `0146` | Закрытие открытых замечаний `REJECT_LOG` (`0090`, `0128`, `0143`) и усиление правил агента | [base.py](../../src/api/schemas/base.py#L254-L350) (`allow_inf_nan=False`, рекурсивные NUL/суррогаты в `list`, `list[Enum]` с индексом и `"must be one of [...]"`), [test_base_invariants.py](../../src/api/tests/test_base_invariants.py) (11 PASS), [REJECT_LOG.md](../REJECT_LOG.md), [AGENTS.md](../../AGENTS.md), [test_scoped_env.py](../../quality/tests/test_scoped_env.py) — PASS. | **VERIFIED** | Нет |

**Отложенные пункты исходного реестра `0120`:** отсутствуют (все 25 задач `0121`–`0145` выполнены).  
**Принятые риски и границы (не являются нарушениями):** перечень [0019-accepted-risks-and-open-backlog.md](../../decisions/0019-accepted-risks-and-open-backlog.md), принятые `MINOR` в [REJECT_LOG.md](../REJECT_LOG.md) (`0138` ×2, `0144` ×1, `0146` ×1), ограничение Werkzeug 3.1.9 для chunked > 20 MiB без `Content-Length` ([0030-redact-error-response-logs.md](../../decisions/0030-redact-error-response-logs.md)).

---

## Новые находки, выявленные по diff

### `AUD-20261221-574fa5f-001` — Рассогласование `relation_type` в `user_relations` / `tag_relations` между MySQL `CHECK` (`utf8mb4_0900_ai_ci`) и Python-сравнением в `_get_relation_pair`

- **Пункт программы:** `A08.1`
- **Приоритет:** **P2**
- **Доказательность:** **E1**
- **Происхождение:** **INTRODUCED** (введено в `0126`, коммит `c854ead`; зафиксировано как «вне области тикета» в [0133-canonical-reaction-types.md](../done/0133-canonical-reaction-types.md#L64)).
- **Нарушенный инвариант:** строка, которую принимает `CHECK`-ограничение БД, должна одинаково интерпретироваться всеми SQL-фильтрами и Python-проекциями (см. [ARCH_INVARIANTS.md](../../ARCH_INVARIANTS.md#L7-L10) и принцип `0133` / [0026-unified-reaction-tables.md](../../decisions/0026-unified-reaction-tables.md)).
- **Объект:** [user_relation.py](../../src/db/scheme/user_relation.py#L36-L46), [tag_relation.py](../../src/db/scheme/tag_relation.py#L31-L41), [user.py](../../src/db/user.py#L1185-L1197).
- **Сценарий и воспроизведение (E1):** в `server-test` (MySQL 8.4.13, `READ COMMITTED`, откаченная транзакция) вставлены `user_relations ('audit_u1', 'audit_u2', 'BLACKLIST')`, `('audit_u1', 'audit_u3', 'subscription')` и `tag_relations ('audit_u1', 'audit_tag', 'BLACKLIST')`, плюс статья `id=7` от `audit_u3` с тегом `'audit_tag'`.
- **Ожидание:** либо MySQL `CHECK` отклоняет `'BLACKLIST'`, либо все читатели интерпретируют строку одинаково.
- **Наблюдение (фактический вывод):**
  - `CHECK` принял `'BLACKLIST'` в обеих таблицах.
  - `get_blacklist_user` → `['audit_u2']`, тогда как `get_user_relations` → `(['audit_u3'], [])` (`'audit_u2'` молча потерян).
  - `get_blacklist_tag` → `['audit_tag']`, тогда как `get_tag_relations` → `([], [])` (`'audit_tag'` молча потерян).
  - `article.feed_get(..., include_nonsub=True)` → `[]` (SQL `WHERE relation_type = 'blacklist'` исключил тег `'audit_tag'`), тогда как `article.feed_get(..., include_nonsub=False)` → `[7]` (через `_get_relation_pair` блокировка тега не сработала).
- **Последствия:** при появлении неканонической строки (`'BLACKLIST'`, `'SUBSCRIPTION'`, диакритика) через прямую запись/миграцию расходятся одиночные и парные запросы `GET /users/me`, а чёрный список пользователей/тегов молча перестаёт действовать в ленте `include_nonsub=false`.
- **Первопричина:** колонка `relation_type` (`String(16)`) наследует `utf8mb4_0900_ai_ci`, тогда как добавленная в `0126` функция `_get_relation_pair` классифицирует строки в Python через `==`.
- **Аналогичные места:** проверены все 12 таблиц `src/db/scheme/` — в `article_reactions` и `comment_reactions` проблема уже закрыта в `0133`; других строковых `CHECK IN (...)` нет.
- **Причина пропуска:** в `0126` проверялись только штатные записи через API (`RelationType.value`), а в `0133` аналог `user_relations`/`tag_relations` был сознательно оставлен за границами тикета.
- **Критерий устранения:** задать `collation="utf8mb4_0900_bin"` на `relation_type` в `UserRelation` и `TagRelation`, перенести классификацию в `_get_relation_pair` на сторону SQL (как в `0133`), синхронизировать [0021-unified-subscription-blacklist-tables.md](../../decisions/0021-unified-subscription-blacklist-tables.md).
- **Проверка от повторения:** unit-тесты в MySQL по образцу [test_canonical_reaction_types.py](../../src/db/tests/test_canonical_reaction_types.py) (отказ неканонических вариантов в обеих таблицах + согласованность на унаследованной `utf8mb4_0900_ai_ci` схеме между одиночными, парными чтениями и `feed_get`).
- **Решение:** `BACKLOG` (обязательный P2; задача [0147](../done/0147-canonical-relation-types.md)).

### `AUD-20261221-574fa5f-002` — Принятый ADR `0028` продолжает предписывать кортежный keyset-предикат, заменённый в `0128`

- **Пункт программы:** `A16.1`
- **Приоритет:** **P2**
- **Доказательность:** **E2**
- **Происхождение:** **INTRODUCED** (возникло при изменении механизма в `0128`, коммит `22a22ba`).
- **Нарушенный инвариант:** синхронизация напрямую затронутых ADR при смене механизма ([AGENTS.md](../../AGENTS.md#L27-L30), скилл `dailytelefrog-decisions`).
- **Объект:** [0028-articles-feed-filters-and-cursor-pagination.md](../../decisions/0028-articles-feed-filters-and-cursor-pagination.md#L28-L37) vs [article_feed.py](../../src/db/article_feed.py#L295-L410).
- **Сценарий и наблюдение (E2):** в `accepted` ADR `0028` (строка 36) указано: *«SQL-запрос применяет keyset-условие `(order_expr, id_expr) < (v, id)` (для `descending`) или `(order_expr, id_expr) > (v, id)` (для `ascending`)»*, а в строке 28 не уточнено, что при `sort_column="creation_date"` используется коррелированный скалярный подзапрос в `WHERE` без производной таблицы `rated_articles`. В коде `0128` кортежное сравнение специально заменено на явную дизъюнкцию `order_expr < v OR (order_expr == v AND id_expr < id)`, так как MySQL 8.4 на кортежном сравнении деградировал до `type=ref`, `key_len=1` (причина P1 `AUD-007`).
- **Последствия:** принятый ADR вводит агентов и разработчиков в заблуждение относительно критического SQL-инварианта ленты.
- **Первопричина и причина пропуска:** в `0128` ADR `0028` не был обновлён при смене SQL-предиката; ревью пропустило несинхронизированный документ.
- **Аналогичные места:** проверены затронутые diff ADR (`0002`, `0010`, `0011`, `0021`, `0022`, `0023`, `0025`, `0026`, `0027`, `0029`, `0030`, `0031`) — иных противоречащих коду предписаний не выявлено (косметическое дополнение по `0021` покрывается в рамках `AUD-20261221-574fa5f-001`).
- **Критерий устранения:** обновить раздел «Решение» и дату `updated` в [0028-articles-feed-filters-and-cursor-pagination.md](../../decisions/0028-articles-feed-filters-and-cursor-pagination.md) (явная дизъюнкция для range-скана MySQL 8.4 и коррелированный фильтр рейтинга без материализации при `sort_column="creation_date"`).
- **Проверка от повторения:** правило `AGENTS.md` п. 8 (обязательный `grep` и синхронизация ADR при смене механизма, усилено в `0146`).
- **Решение:** `BACKLOG` (обязательный P2; задача [0148](../done/0148-sync-adr-0028-feed-cursor.md)).

---

## Покрытие и метрики

- **Покрытие выбранных пунктов программы `v1` (область регрессии):** **27 / 27 (100%)** применимых пунктов проверены с определённым результатом:
  - **PASS (25):** `A01.3`, `A02.2`, `A03.2`, `A03.3`, `A04.2`, `A07.1`, `A07.2`, `A07.3`, `A08.2`, `A09.1`, `A09.2`, `A10.2`, `A11.3`, `A12.1`, `A12.2`, `A12.3`, `A13.1`, `A13.2`, `A13.3`, `A14.2`, `A14.3`, `A15.1`, `A15.2`, `A16.2`, `A16.3`.
  - **FAIL (2, оба P2):** `A08.1` (`AUD-20261221-574fa5f-001`), `A16.1` (`AUD-20261221-574fa5f-002`, в пределах затронутых diff ADR).
  - С учётом 21 неизменённого `PASS` из исходного отчёта `0120`: **48 / 48** пунктов программы определены (46 `PASS`, 2 `FAIL` уровня P2).
- **Доля подтверждённых исправлений (`VERIFIED`):**
  - По исходному реестру `0120`: **27 / 27 (100%)** (`3/3` P0, `10/10` P1, `14/14` P2).
  - По выполненным задачам итерации (`0121`–`0146`): **26 / 26 (100%)**.
- **Открытые нарушения по всему реестру (уникальные подтверждённые):** **P0 = 0, P1 = 0, P2 = 2**.
- **Происхождение открытых нарушений (от 2 уникальных подтверждённых):**
  - `INTRODUCED`: **2 / 2 (100%)**
  - `REGRESSION`: **0 / 2 (0%)**
  - `INCOMPLETE`: **0 / 2 (0%)**
  - `MISSED`: **0 / 2 (0%)**
- **Опровергнутые кандидаты:** `0`.

---

## Обязательный план устранения остатка P0–P2

Блокеров P0 и P1 нет — можно переходить к продуктовой фиче `0086`. Два оставшихся P2 обязательны к исправлению и независимы друг от друга (могут выполняться параллельно с продуктовыми фичами):

1. **`AUD-20261221-574fa5f-001` (P2, без зависимостей, задача [0147](../done/0147-canonical-relation-types.md)):** привести `user_relations.relation_type` и `tag_relations.relation_type` к `utf8mb4_0900_bin`, перенести классификацию в `_get_relation_pair` в SQL, добавить MySQL-тесты по образцу `0133` и обновить ADR `0021`.
   - *AC:* MySQL отклоняет неканонические значения регистра/диакритики/пробелов в обеих таблицах; на унаследованной CI-схеме одиночные, парные чтения и `feed_get` (`include_nonsub=True/False`) возвращают одинаковый результат.
2. **`AUD-20261221-574fa5f-002` (P2, без зависимостей, задача [0148](../done/0148-sync-adr-0028-feed-cursor.md)):** актуализировать [0028-articles-feed-filters-and-cursor-pagination.md](../../decisions/0028-articles-feed-filters-and-cursor-pagination.md) под реализацию `0128` (дизъюнктивный предикат курсора и отсутствие `rated_articles` при `sort_column="creation_date"`).
   - *AC:* текст ADR `0028` соответствует `src/db/article_feed.py`, не упоминает кортежный keyset-предикат как действующую реализацию.

---

## Неблокирующие замечания (P3, без тикетов и ROADMAP)

- [audit_prep.py](../../quality/audit_prep.py#L41-L56): `_collect_c901_functions` не включает `deployment/scoped_env.py` (в `make verify` правило `C901` на этом файле всё равно проверяется через `collect_ruff_findings`).
- [guard.py](../../quality/guard.py#L45-L49): построчный regex `SKIP_OR_XFAIL_RE` не перехватывает обфусцированные/многострочные обходы (`from pytest import mark as m`, `import pytest as p; p.skip(...)`, многострочный импорт, `@unittest.skip`) — осознанное ограничение заморозки AST-чекеров в `quality/` (ADR `0019` §1.1.4).
- Мелкие устаревшие комментарии: [comment.py](../../src/db/comment.py#L24) (упоминание удалённой `rating`), [comment.py](../../src/db/comment.py#L575) (`get_tree` вместо `from_article`), [helpers.py](../../tests/helpers.py#L735-L762) (на будущее: `_apply_list_schema_fields` не разыменовывает `$ref` внутри `items`, сейчас все 7 схем тегов инлайновые).
