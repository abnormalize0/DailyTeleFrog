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

## Продуктовые фичи

34. [0086](0086-public-user-profile-endpoint.md) — добавить публичный профиль пользователя `GET /users/{username}`.
35. [0087](0087-article-edit-endpoint.md) — добавить редактирование статьи для главного автора.
36. [0005](0005-article-drafts.md) — добавить черновики статей.
37. [0003](0003-communities.md) — добавить сообщества.

---

## Опциональный бэклог оптимизаций (только по данным профайлера)

38. ~~[0032](done/0032-unify-db-single-query-existence.md) — унифицировать проверку существования в `src/db/` на одиночный `SELECT`.~~
39. ~~[0023](done/0023-consistent-reaction-counts.md) — считать лайки, дизлайки и рейтинг согласованно без повторных `COUNT(*)`.~~
40. ~~[0025](done/0025-avoid-triple-body-serialization.md) — убрать повторную JSON-сериализацию `body` и `preview` при публикации статьи.~~
41. ~~[0027](done/0027-optimize-user-get-rating.md) — перевести расчёт `user.get_rating` с выгрузки ID и `IN (...)` на SQL `JOIN` + `COUNT`.~~
