# Порядок решения задач бэкенда

Рекомендуемый порядок выполнения открытых задач из `issues/` (`0003`–`0080`).

**Принцип сортировки:** сначала ускорение тестов, расчистка мёртвого кода и базовые контракты слоёв и ошибок, чтобы не переписывать код и тесты дважды; затем валидация входных данных в уже едином формате; далее критичные баги корректности, гонок и безопасности; затем схема БД и производительность; после этого — улучшения API-контракта (требующие синхронизации с клиентом), продакшн-инфраструктура и в конце — новые продуктовые фичи.

---

## Этап 0. Ускорение работы и синхронизация правил

Сразу снимает противоречия в документации, убирает лишнюю паузу при прогоне `make test` и чистит файлы перед работой с логированием и WSGI.

1. ~~[0034](done/0034-sync-docs-decisions-and-skills.md) — закрыть уже выполненную задачу `0004` (перенести в `issues/done/`), перевести ADR `0009` в `accepted`, исправить правило именования моделей в скиле БД.~~ *(выполнено)*
2. ~~[0041](done/0041-portable-tests-and-mysql-healthcheck.md) — отвязать тесты от `/app` и `../.env`, заменить `sleep 30s` в `Makefile` на проверку готовности MySQL (экономит время на каждом прогоне `make test` во всех последующих задачах и открывает локальный запуск).~~ *(выполнено)*
3. ~~[0028](done/0028-remove-sqlite-legacy-dead-code.md) — удалить мёртвый SQLite-код в `start.py` и `src/config.py`, убрать пустой `db_api.log`, обновить `README.md` (чистит файлы до задач по логированию и WSGI).~~ *(выполнено)*

---

## Этап 1. Базовые контракты слоёв и ошибок

Выполняется до массовых правок в `src/db/` и валидации, чтобы не переделывать интерфейсы и проверки дважды.

4. ~~[0033](done/0033-safe-status-interface.md) — сделать интерфейс `Status` безопасным через фабрики `Status.ok` / `Status.error` и валидацию в `__init__`.~~ *(выполнено)*
5. ~~[0031](done/0031-decouple-db-from-flask-and-cleanup-proxies.md) — отвязать `src/db/` и `request_status.py` от Flask/HTTP и убрать однострочные прокси в `backend.py`.~~ *(выполнено)*
6. ~~[0030](done/0030-flask-json-responses-and-options-sync.md) — перевести JSON-ответы API на нативный Flask и добавить проверку синхронности `OPTIONS`.~~ *(выполнено)*
7. ~~[0029](done/0029-unify-validation-422-and-pointer-detail.md) — разделить `400` и `422`, перейти на `pointer`/`detail` и унифицировать валидацию *(ключевая точка: все задачи этапа 2 пишутся уже под этот формат)*.~~ *(выполнено)*

---

## Этап 2. Валидация входных данных

Реализуется сразу в едином формате ошибок и валидации из [0029](done/0029-unify-validation-422-and-pointer-detail.md).

8. ~~[0016](done/0016-mutable-default-in-type-defaults.md) — убрать разделяемый изменяемый список в `api_info.type_defaults`.~~ *(выполнено)*
9. ~~[0010](done/0010-reject-invalid-json-body.md) — отклонять некорректное JSON-тело запроса во всех методах.~~ *(выполнено в рамках [0029](done/0029-unify-validation-422-and-pointer-detail.md))*
10. ~~[0014](done/0014-reject-unknown-request-fields.md) — отклонять неизвестные поля в JSON-теле и query-строке запросов.~~ *(выполнено)*
11. ~~[0018](done/0018-reject-nul-and-control-chars.md) — запретить NUL-символы во всех входных данных и управляющие символы в однострочных полях.~~ *(выполнено)*
12. ~~[0011](done/0011-articles-indexes-validation.md) — ограничить значения и длину параметра `indexes` в `GET /articles`.~~ *(выполнено)*
13. ~~[0020](done/0020-sync-article-data-tags-field.md) — синхронизировать поле `tags` в `GET /articles/{id}/data` между `api_info` и `backend`.~~ *(выполнено)*
14. ~~[0042](done/0042-reject-duplicate-scalar-query-params.md) — отклонять дублирующиеся скалярные query-параметры в `shared.read_query`.~~ *(выполнено)*
15. ~~[0043](done/0043-deduplicate-route-docstrings-validation-rules.md) — убрать дублирование правил валидации `api_info` в докстрингах роутов.~~ *(выполнено)*

---

## Этап 3. Критические баги корректности, гонок и безопасности

Задача [0008](done/0008-case-insensitive-comparisons.md) идёт первой в этапе, так как устраняет расхождение регистра между MySQL и Python, от которого зависят проверки в `0009`, `0012`, `0015` и `0021`.

16. ~~[0008](done/0008-case-insensitive-comparisons.md) — устранить расхождение сравнения строк (регистра) между MySQL и Python.~~ *(выполнено)*
17. ~~[0021](done/0021-user-lookup-ambiguous-args.md) — запретить одновременную передачу `username` и `email` в `is_user_not_exist` и `check_password`.~~ *(выполнено)*
18. ~~[0012](done/0012-auth-revocation-race.md) — исключить гонку отзыва токенов и удаления аккаунта против `login` и `refresh`.~~ *(выполнено)*
19. ~~[0017](done/0017-login-timing-attack.md) — выровнять время ответа `POST /auth/login` при несуществующем пользователе (защита от timing-атаки).~~ *(выполнено)*
20. ~~[0006](done/0006-account-security.md) — усилить безопасность аккаунтов (защита refresh-токенов, отзыв чужого токена в `POST /auth/logout`, rate limiting).~~ *(выполнено)*
21. ~~[0009](done/0009-subscription-blacklist-race.md) — исключить одновременную подписку и блокировку при параллельных запросах.~~ *(выполнено)*
22. ~~[0019](done/0019-deleted-author-feed-filter-leak.md) — скрыть авторство удалённых аккаунтов в фильтрах ленты `GET /articles`.~~ *(выполнено)*
23. ~~[0013](done/0013-comment-tree-iterative.md) — убрать рекурсию (`500 RecursionError`), `O(N²)` и недетерминированный порядок при сборке дерева комментариев *(подготовка к [0026](0026-enrich-article-comments-tree.md))*.~~ *(выполнено)*
24. ~~[0044](done/0044-articles-filter-lists-max-items.md) — ограничить длину списочных фильтров в `GET /articles` (`max_items`), чтобы исключить `500` от лимита таблиц MySQL при большом числе `include_tags`.~~ *(выполнено)*
25. ~~[0045](done/0045-auth-concurrency-tests-hardening.md) — добавить unit-тест `require_auth(lock_user=True)` и убрать зависимость от `time.sleep` в e2e-тестах гонок авторизации.~~ *(выполнено)*
26. ~~[0061](done/0061-stage-3-full-audit.md) — провести полный аудит бэкенда после Этапа 3, сформировать по его итогам новые задачи/этапы и добавить их в `ROADMAP.md`.~~ *(выполнено)*

---

## Этап 3.5. Исправления по итогам аудита Этапа 3

Закрывает критичные/высокие дефекты конкурентности, безопасности и валидации, выявленные в [0061](done/0061-stage-3-full-audit.md), до перестройки схемы и запросов в Этапе 4.

27. [0066](0066-reactions-concurrent-put-delete-stale-data.md) — исправить `StaleDataError` (`500`) при конкурентных `PUT` и `DELETE` реакций на статьи и комментарии.
28. [0067](0067-nested-json-recursion-and-nan-rejection.md) — исключить `500 RecursionError` на глубоко вложенном JSON и запретить `NaN`/`Infinity`.
29. [0068](0068-optional-auth-malformed-header-401.md) — возвращать `401` в `optional_auth` при неверном или пустом заголовке `Authorization`.
30. [0069](0069-toctou-parent-soft-delete-and-auth-write-races.md) — закрыть TOCTOU при записи в удалённого родителя и гонки отзыва токена при операциях записи.
31. [0070](0070-users-me-patch-new-target-deadlock.md) — исключить deadlock `1213` в `PATCH /users/me` при параллельной регистрации нового целевого пользователя.
32. [0071](0071-integrity-error-mysql-code-and-silent-fallbacks.md) — проверять код `1062` в `IntegrityError` и убрать тихие фолбэки в `src/db/` и `backend.py`.
33. [0072](0072-request-amplification-requested-data-and-list-limits.md) — устранить амплификацию запросов в `requested_data` и добавить `max_items` в схемах.
34. [0073](0073-hash-auth-tokens-in-db.md) — хранить `access_tokens` и `refresh_tokens` в БД в виде SHA-256 хеша.
35. [0079](0079-sync-docs-adr-skills-after-stage-3.md) — синхронизировать ADR (`0002`, `0004`, `0007`, `0011`, `0012`, `0019`, `0021`), скиллы, докстринги и `README`/`docs` после Этапа 3 и `0056`.

---

## Этап 4. Схема БД и производительность

Сначала переименовывается таблица и унифицируются запросы существования, затем оптимизируются выборки и агрегации.

36. [0035](0035-rename-article-preview-table-plural.md) — переименовать таблицу `article_preview` в `article_previews` *(до рефакторинга запросов к статьям)*.
37. [0032](0032-unify-db-single-query-existence.md) — унифицировать проверку существования в `src/db/` на одиночный `SELECT`.
38. [0022](0022-avoid-full-row-fetches.md) — убрать лишние полные вычитки `Article`/`User` и перевести сборку ленты на пакетные запросы.
39. [0023](0023-consistent-reaction-counts.md) — считать лайки, дизлайки и рейтинг согласованно без повторных `COUNT(*)`.
40. [0024](0024-sql-pagination-and-tie-breaker.md) — перенести пагинацию ленты в SQL (`LIMIT`/`OFFSET`) и добавить вторичный ключ сортировки *(после [0008](done/0008-case-insensitive-comparisons.md) и [0011](done/0011-articles-indexes-validation.md))*.
41. [0025](0025-avoid-triple-body-serialization.md) — убрать повторную JSON-сериализацию `body` и `preview` при публикации статьи.
42. [0027](0027-optimize-user-get-rating.md) — перевести расчёт `user.get_rating` с выгрузки ID и `IN (...)` на SQL `JOIN` + `COUNT`.
43. [0074](0074-db-composite-indexes-and-is-deleted-default.md) — добавить составные индексы БД (`comments`, `articles`) и `server_default=false()` для `is_deleted`.
44. [0062](0062-stage-4-full-audit.md) — провести полный аудит бэкенда после Этапа 4, сформировать по его итогам новые задачи/этапы и добавить их в `ROADMAP.md`.

---

## Этап 5. Улучшение API-контракта (требует синхронизации с клиентом)

45. ~~[0056](done/0056-contract-first-openapi.md) — перевести REST API на подход Contract-First (Pydantic v2 + автогенерация `openapi.json`) *(первым пунктом этапа, чтобы дальнейшие изменения контракта сразу шли через схемы)*.~~ *(выполнено)*
46. ~~[0057](done/0057-escalate-contract-schema-mismatch.md) — эскалировать `contract-schema-mismatch` из `REJECT_LOG.md` в детерминированные проверки `src/api/tests/test_openapi.py` *(сверка `schemas.<Name>` в докстрингах роутов и nullable-согласованности `AuthorPreview`/`UserMeDataResponse` с `scheme.User`)*.~~ *(выполнено в рамках [0058](done/0058-escalate-open-reject-log-checks.md))*
47. [0026](0026-enrich-article-comments-tree.md) — отдавать метаданные и реакции комментариев сразу в `GET /articles/{id}` *(после [0013](done/0013-comment-tree-iterative.md) и [0023](0023-consistent-reaction-counts.md))*.
48. [0015](0015-subscriptions-blacklists-rest-endpoints.md) — вынести подписки и блокировки в отдельные REST-эндпоинты с поддержкой снятия *(после [0008](done/0008-case-insensitive-comparisons.md) и [0009](done/0009-subscription-blacklist-race.md))*.
49. [0046](0046-comment-delete-permissions.md) — запретить удаление своего комментария и разрешить удаление автору статьи *(после принятия `decisions/0016`)*.
50. [0075](0075-openapi-regex-anchors-and-json-schema-keywords.md) — заякорить regex `pattern` и привести `server/openapi.json` к стандарту JSON Schema 2020-12.
51. [0076](0076-remove-legacy-api-validation-layer.md) — удалить legacy-слой валидации (`legacy_schema.py` и обёртки `shared.py`/`api_info.py`) и перевести `test_shared.py`.
52. [0063](0063-stage-5-full-audit.md) — провести полный аудит бэкенда после Этапа 5, сформировать по его итогам новые задачи/этапы и добавить их в `ROADMAP.md`.

---

## Этап 6. Продакшн-инфраструктура и логирование

Сначала готовятся инициализация пула БД, CORS и потоковое логирование, затем сервер переводится на Gunicorn, и в конце фиксируются зависимости и очищаются Docker-образы.

53. [0037](0037-sqlalchemy-pool-and-engine-init.md) — явная `init_db(url)` на старте + `pool_pre_ping=True`, `pool_recycle=3600` *(готовит `shared.py` к WSGI-фабрике)*.
54. [0039](0039-restrict-cors-origins.md) — ограничить CORS через `CORS_ORIGINS` (fail-closed).
55. [0040](0040-logging-decorators-and-stdout-stream.md) — переставить `@safe_api` внутрь, добавить `@functools.wraps`, перевести логи на `StreamHandler` (`stdout`/`stderr`) *(готовит логирование к многопроцессному Gunicorn и [0007](0007-sensible-logging.md))*.
56. [0007](0007-sensible-logging.md) — писать в лог только операции и полезные данные (без 16 МБ тел) + `MAX_CONTENT_LENGTH` *(после [0040](0040-logging-decorators-and-stdout-stream.md))*.
57. [0036](0036-gunicorn-wsgi-server.md) — перевести продакшн и e2e-тесты на WSGI-сервер Gunicorn *(опирается на `0037`, `0039`, `0040`, `0041`)*.
58. [0038](0038-docker-secrets-and-pinned-requirements.md) — убрать секреты из Docker-образов, добавить `.dockerignore`, зафиксировать версии и разделить `requirements.txt` / `requirements-dev.txt` с multi-stage сборкой *(после `0036`, чтобы `gunicorn` сразу зафиксировать в `requirements.txt`, и после `0041`, чтобы тесты не искали `/app/.env`)*.
59. [0064](0064-stage-6-full-audit.md) — провести полный аудит бэкенда после Этапа 6, сформировать по его итогам новые задачи/этапы и добавить их в `ROADMAP.md`.

---

## Этап 7. Новые продуктовые фичи

60. [0005](0005-article-drafts.md) — добавить черновики статей.
61. [0003](0003-communities.md) — добавить сообщества.
62. [0065](0065-stage-7-full-audit.md) — провести полный аудит бэкенда после Этапа 7, сформировать по его итогам новые задачи/этапы и добавить их в `ROADMAP.md`.

---

> **Памятка:** задача [0004](done/0004-api-atomicity.md) выполнена в коде и перенесена в `issues/done/` в рамках [0034](done/0034-sync-docs-decisions-and-skills.md).

---

## Техдолг качества (Quality Gate baseline)

Список изолированных задач по разбору legacy-долга, зафиксированного в [QUALITY_DEBT.md](../QUALITY_DEBT.md) и `quality/quality_baseline.json`. Порядок ниже — рекомендуемый (от самых массовых и дешёвых правок к декомпозиции крупных модулей):

- ~~[0047](done/0047-explicit-all-exports-scheme-and-routes.md) — Явные `__all__`-экспорты в `src/db/scheme/__init__.py` и `src/api/routes/__init__.py` (закрывает `34`× `ruff F401` и массово снимает `mypy [attr-defined]`).~~ *(выполнено)*
- ~~[0048](done/0048-e2e-requests-timeouts.md) — Добавить таймауты в HTTP-запросы e2e-тестов (`ruff S113`, `305` вызовов `requests.*` в `tests/`).~~ *(выполнено)*
- ~~[0049](done/0049-cleanup-ruff-style-and-security-debt.md) — Устранить оставшиеся `88` legacy-предупреждений стиля и безопасности `ruff` (`E501`, `SIM*`, `UP*`, `RUF013`, `E714`/`E721`, `S*`).~~ *(выполнено)*
- ~~[0050](done/0050-reduce-cyclomatic-complexity.md) — Снизить цикломатическую сложность `5` функций (`ruff C901 > 10` в `src/api/shared.py`, `src/db/article.py`, `src/request_status.py`, `tests/helpers.py`).~~ *(выполнено)*
- ~~[0051](done/0051-strict-mypy-typing-src.md) — Привести производственный код `src/` к `mypy --strict` *(после [0047](done/0047-explicit-all-exports-scheme-and-routes.md))*.~~ *(выполнено)*
- ~~[0052](done/0052-strict-mypy-typing-tests.md) — Привести unit- и e2e-тесты к `mypy --strict` (`334` ошибки, с согласованием правки существующих тестов).~~ *(выполнено)*
- ~~[0053](done/0053-remove-legacy-lint-suppressions.md) — Убрать legacy-подавления `# noqa` и `# type: ignore` (`8` директив).~~ *(выполнено)*
- [0054](0054-decompose-oversized-src-modules.md) — Декомпозировать `4` крупных модуля `src/` сверх лимита `400` строк *(после оптимизаций Этапа 4 [`0022`–`0027`])*.
- ~~[0055](done/0055-decouple-log-from-api-and-flask.md) — Отвязать `src/log.py` от слоя `src/api/` и `Flask` *(учесть при реализации [0040](0040-logging-decorators-and-stdout-stream.md))*.~~ *(выполнено)*
- ~~[0058](done/0058-escalate-open-reject-log-checks.md) — Эскалировать открытые записи `REJECT_LOG.md` в детерминированные проверки (включая [0057](done/0057-escalate-contract-schema-mismatch.md)) и зафиксировать неформализуемые записи.~~ *(выполнено)*
- ~~[0059](done/0059-escalate-weak-tests-reject-log.md) — Эскалировать 2 открытые записи `weak-tests` из `REJECT_LOG.md` в детерминированные проверки (или зафиксировать неформализуемые части).~~ *(выполнено)*
- [0060](0060-forbid-ignored-wait-helper-result.md) — Запретить игнорирование возвращаемого результата `wait_for_*` в тестах (`tests/routes/test_concurrency.py` + `quality/weak_test_checks.py`).
- ~~[0077](done/0077-expand-e2e-concurrency-and-soft-delete-tests.md) — Расширить e2e-тесты гонок, `soft-delete` и безопасности аккаунта (`tests/routes/`).~~ *(выполнено)*
- ~~[0078](done/0078-guard-all-test-helper-modules.md) — Распространить `guard.py` на все вспомогательные модули в `tests/` и исключить `src/conftest.py` из `src` (`quality/`).~~ *(выполнено)*
- ~~[0080](done/0080-escalate-db-concurrency-reject-log.md) — Эскалировать открытые записи `db-concurrency` из `REJECT_LOG.md` в детерминированные AST-проверки (`quality/` + `REJECT_LOG.md`).~~ *(выполнено)*

> **После каждой задачи из этого списка:** обновить `quality/quality_baseline.json` (`.venv/bin/python quality/quality_gate.py --write-baseline`) и [QUALITY_DEBT.md](../QUALITY_DEBT.md) с согласованным `ALLOW_PROTECTED_PATHS=server/quality/quality_baseline.json make verify` (принцип zero-growth: долг может только уменьшаться).
