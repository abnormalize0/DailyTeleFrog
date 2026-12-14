# Порядок решения задач бэкенда

Рекомендуемый порядок выполнения открытых задач из `issues/`.

---

## Продакшн-инфраструктура

1. ~~[0037](done/0037-sqlalchemy-pool-and-engine-init.md) — явная `init_db(url)` на старте + `pool_pre_ping=True`, `pool_recycle=3600`.~~
2. ~~[0039](done/0039-restrict-cors-origins.md) — ограничить CORS через `CORS_ORIGINS` (fail-closed).~~
3. ~~[0040](done/0040-logging-decorators-and-stdout-stream.md) — переставить `@safe_api` внутрь, добавить `@functools.wraps`, перевести логи на `StreamHandler` (`stdout`/`stderr`).~~
4. ~~[0007](done/0007-sensible-logging.md) — писать в лог только операции и полезные данные (без 16 МБ тел) + `MAX_CONTENT_LENGTH` *(после [0040](done/0040-logging-decorators-and-stdout-stream.md))*.~~
5. ~~[0036](done/0036-gunicorn-wsgi-server.md) — перевести продакшн и e2e-тесты на WSGI-сервер Gunicorn *(опирается на `0037`, `0039`, `0040`, `0041`)*.~~
6. ~~[0038](done/0038-docker-secrets-and-pinned-requirements.md) — убрать секреты из Docker-образов, добавить `.dockerignore`, зафиксировать версии и разделить `requirements.txt` / `requirements-dev.txt`.~~

---

## БД и API для клиента

7. ~~[0024](done/0024-sql-pagination-and-tie-breaker.md) — перенести пагинацию ленты в SQL (`LIMIT`/`OFFSET`) и добавить вторичный ключ сортировки.~~
8. ~~[0022](done/0022-avoid-full-row-fetches.md) — убрать лишние полные вычитки `Article`/`User` и перевести сборку ленты на пакетные запросы.~~
9. ~~[0074](done/0074-db-composite-indexes-and-is-deleted-default.md) — добавить составные индексы БД (`comments`, `articles`) и `server_default=false()` для `is_deleted`.~~
10. ~~[0076](done/0076-remove-legacy-api-validation-layer.md) — удалить legacy-слой валидации (`legacy_schema.py` и обёртки `shared.py`/`api_info.py`) и перевести `test_shared.py`.~~
11. ~~[0026](done/0026-enrich-article-comments-tree.md) — отдавать метаданные и реакции комментариев сразу в `GET /articles/{id}`.~~
12. ~~[0015](done/0015-subscriptions-blacklists-rest-endpoints.md) — вынести подписки и блокировки в отдельные REST-эндпоинты с поддержкой снятия.~~
13. ~~[0046](done/0046-comment-delete-permissions.md) — запретить удаление своего комментария и разрешить удаление автору статьи *(после принятия `decisions/0016`)*.~~

---

## Исправления, валидация и окружение (по итогам аудита 2026-12-08, см. [0093](done/0093-full-audit-2026-12-08.md))

14. ~~[0092](done/0092-sync-adrs-rules-and-docs.md) — синхронизировать устаревшие ADR (`0009`, `0021`), правила агента (`AGENTS.md` / скиллы) и документацию (`README.md`, `ROADMAP.md`).~~
15. ~~[0082](done/0082-unified-reaction-tables.md) — объединить таблицы реакций в `article_reactions` и `comment_reactions` (взаимоисключение лайка и дизлайка на уровне БД).~~
16. ~~[0091](done/0091-reproducible-env-pinned-versions-and-db-bootstrap.md) — зафиксировать и выровнять версии всех зависимостей/утилит и сделать поднятие БД и окружения с нуля (`init-db`, `make run`, `/health`).~~
17. ~~[0089](done/0089-auth-fields-max-length.md) — добавить защитные ограничения `max_length` на поля auth и паролей при глобальном лимите `MAX_CONTENT_LENGTH = 20 MB`.~~
18. ~~[0085](done/0085-tag-edge-whitespace-validation.md) — запретить или нормализовать крайние пробелы в тегах.~~
19. ~~[0090](done/0090-native-pydantic-validation-and-drop-options-schema.md) — удалить legacy-схемы `OPTIONS` и перевести валидацию API на нативный Pydantic v2 *(до ревизии контрактов и новых фич)*.~~
20. ~~[0084](done/0084-comment-author-preview-and-soft-delete.md) — отдавать `author_preview` в комментариях `GET /articles/{id}` со скрытием удалённых авторов и обновить `decisions/0005`.~~
21. ~~[0083](done/0083-articles-feed-filters-and-pagination.md) — расцепить фильтры дат/рейтинга от `sort_column`, убрать тихий игнор `include_nonsub=false` для гостей и пересмотреть пагинацию `GET /articles`.~~
22. ~~[0088](done/0088-comment-resource-get-contract.md) — привести `GET /comments/{id}` в соответствие с `Location: /comments/{id}` и симметрией `/articles/{id}`.~~

---

## Исправления, надёжность и долг (по итогам аудита 2026-12-11, см. [0094](done/0094-full-audit-2026-12-11.md))

### P0 (до продуктовых фич)

23. ~~[0095](done/0095-int-bounds-and-username-path-nul-validation.md) — ограничить целочисленные границы в API и `decode_cursor` (защита от MySQL `ERROR 1367` → `500`) и запретить `\x00` в path `<username>`.~~
24. ~~[0096](done/0096-fix-auth-concurrency-tests-and-cover-gaps.md) — починить проверки в `tests/routes/test_concurrency.py` (тавтология SHA-256, `_wait_for_processlist`, `GET_LOCK`, `assert_error`) и дозакрыть Auth-гонки.~~
25. ~~[0097](done/0097-fix-makefile-test-env-and-gunicorn-prod-image.md) — починить `Makefile` (`test-env`/`test`), `prod`-образ Gunicorn (`--no-control-socket`, read-only код) и очистку `lastpid.txt`.~~

### P1 (архитектура, контракты и документация)

26. ~~[0098](done/0098-sync-adrs-docs-and-skills-after-audit.md) — синхронизировать ADR (`0004`, `0007`, `0011`, `0023`–`0025`, `0029`), корневые `.md` и скиллы (убрать ссылки на `superseded 0020`, `field_meta`, `OPTIONS`, `ArticleLike`).~~
27. ~~[0099](done/0099-narrow-user-integrity-error-and-login-validator.md) — фильтровать только MySQL `1062` в `user.add_user`/`update_email` и перенести XOR-валидацию логина в `AuthLoginPostRequest`.~~
28. ~~[0100](done/0100-optimize-comment-data-and-article-delete-queries.md) — убрать лишние SQL-запросы и полные вычитки в `db/comment.py` (`is_liked`/`is_disliked`, `add`) и `db/article.py` (`delete`, `_remove_reaction`).~~
29. ~~[0101](done/0101-strengthen-openapi-tests-and-db-connect-timeout.md) — усилить контрактные тесты OpenAPI (`url_map` ↔ `registry`, уникальность `operationId`, убрать 5 висячих query-схем) и добавить `connect_timeout` / `HEALTHCHECK`.~~

### P2 (очистка и гигиена)

30. ~~[0102](done/0102-deduplicate-validation-and-db-mode-helpers.md) — устранить дублирующиеся хелперы валидации, списки `*_DATA_FIELDS`, маппинг режимов БД и лишние обходы 16 МБ JSON.~~
31. ~~[0103](done/0103-remove-production-unused-code.md) — удалить продакшн-мёртвый код, скрытый от `vulture` юнит-тестами.~~
32. ~~[0104](done/0104-tighten-quality-gate-and-engine-init-tests.md) — подтянуть Quality Gate (`mypy quality`, `import-linter`, `audit_prep.py`, `pyproject.toml`) и тестовую гигиену (`test_engine_init.py`).~~
33. ~~[0105](done/0105-update-docker-prod-contents-and-dependencies.md) — очистить `prod`-образ от тестов и обновить Docker/зависимости (`mysql:8.4`, `mysqlclient`, `requirements-dev.txt`, `.env.example`).~~

---

## Исправления, надёжность и долг (по итогам аудита 2026-12-14, см. [0106](done/0106-full-audit-2026-12-14.md))

### P0 (до продуктовых фич)

34. [0107](0107-lock-users-me-patch-and-fix-auth-concurrency-gaps.md) — взять `lock_user=True` в `PATCH /users/me` (устранить `S → X` deadlock `1213` → `500`, мутацию удалённого аккаунта и потерю `user_name_history`) и закрыть пробелы Auth-гонок в `test_concurrency.py`.

### P1 (SQL/снимки, Quality Gate и синхронизация документации)

35. [0108](0108-fix-feed-keyset-cursor-mysql-range-seek.md) — развернуть keyset-курсор `tuple_` в `GET /articles` под O(1) `type='range'` seek MySQL 8.4 и протолкнуть курсор до рейтинга при `sort_column="creation_date"`.
36. [0109](0109-fix-comment-from-article-authors-snapshot.md) — загружать авторов в `comment.from_article` прямым `users WHERE username IN (...)` (убрать аномалию `READ COMMITTED` с ложным `{"is_deleted": True}` и тяжёлый `SELECT DISTINCT ... JOIN comments`).
37. [0110](0110-unify-single-snapshot-reaction-and-relation-reads.md) — читать взаимоисключающие `(is_liked, is_disliked)` и `(sub_*, blocked_*)` за один `SELECT`-снимок в `backend.py`, `src/db/*` и `article_feed.py`.
38. [0111](0111-fix-audit-prep-gitignore-and-quality-gate-config.md) — починить `quality/audit_prep.py` (`-r`, `requirements-base.txt`), добавить `/venv` в `.gitignore`, выровнять `import-linter` и `quality/install-hooks.sh`.
39. [0112](0112-restore-strict-mypy-for-e2e-tests.md) — исправить 117 ошибок `mypy --strict` в `tests/` и вернуть `tests` в `quality/quality_checks.py`.
40. [0113](0113-fix-test-engine-leaks-and-wsgi-sqlite-fallback.md) — устранить утечки `Engine` в `test_api_health.py`, `test_article_serialization.py`, `conftest.py` и убрать сломанный SQLite-фолбэк из `test_wsgi.py`.
41. [0114](0114-sync-skills-audit-prompt-and-adrs-after-audit.md) — синхронизировать скиллы (`dailytelefrog-db-schema`, `dailytelefrog-self-review`), `architectural-audit.md`, ADR (`0009`, `0014`, `0023`, `0025`, `0027`), `README.md` и `docs/dev-commands.md`.

### P2 (валидация, MySQL 8.4, очистка и гигиена)

42. [0115](0115-harden-strict-input-model-and-endpoint-structure-checks.md) — закрыть латентные пробелы `_StrictInputModel` (`allow_inf_nan`, вложенные `list`, `list[Enum]`) и обновить `check_endpoint_structure` (`x-no-edge-whitespace`, убрать мёртвый `item_min`).
43. [0116](0116-replace-mysql84-deprecated-values-and-add-comment-rating-index.md) — убрать deprecated `VALUES()` в 4 UPSERT под MySQL 8.4 и добавить составной индекс `comments(author_username, is_deleted, article_id)` для `user.get_rating`.
44. [0117](0117-remove-dead-comment-helpers-and-batch-user-patch.md) — удалить продакшн-мёртвые `comment.is_deleted`/`comment.creation_date`, объединить многополевой `PATCH /users/me` в 1 `SELECT` + 1 `UPDATE` и почистить недостижимые ветки/докстринги `src/backend.py`.
45. [0118](0118-harden-makefile-docker-build-and-pin-werkzeug.md) — подтянуть `Makefile` (`test-env`, `restart-server`), зафиксировать `Werkzeug` в `requirements-base.txt` и очистить `prod`-образ / `.dockerignore`.
46. [0119](0119-cleanup-e2e-test-assertions-and-helper-duplication.md) — усилить ассерты e2e-тестов (`test_logging.py`, 12 `.json()`, 28 захардкоженных ID), убрать дубли `_capture_sql`/`_encode_raw_cursor` и расширить `test_exports.py`/`test_request_status.py`.

---

## Продуктовые фичи

47. [0086](0086-public-user-profile-endpoint.md) — добавить публичный профиль пользователя `GET /users/{username}`.
48. [0087](0087-article-edit-endpoint.md) — добавить редактирование статьи для главного автора.
49. [0005](0005-article-drafts.md) — добавить черновики статей.
50. [0003](0003-communities.md) — добавить сообщества.

---

## Опциональный бэклог оптимизаций (только по данным профайлера)

51. ~~[0032](done/0032-unify-db-single-query-existence.md) — унифицировать проверку существования в `src/db/` на одиночный `SELECT`.~~
52. ~~[0023](done/0023-consistent-reaction-counts.md) — считать лайки, дизлайки и рейтинг согласованно без повторных `COUNT(*)`.~~
53. ~~[0025](done/0025-avoid-triple-body-serialization.md) — убрать повторную JSON-сериализацию `body` и `preview` при публикации статьи.~~
54. ~~[0027](done/0027-optimize-user-get-rating.md) — перевести расчёт `user.get_rating` с выгрузки ID и `IN (...)` на SQL `JOIN` + `COUNT`.~~
