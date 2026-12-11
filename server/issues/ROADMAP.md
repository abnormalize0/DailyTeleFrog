# Порядок решения задач бэкенда

Рекомендуемый порядок выполнения открытых задач из `issues/`.

---

## Продакшн-инфраструктура

1. ~~[0037](done/0037-sqlalchemy-pool-and-engine-init.md) — явная `init_db(url)` на старте + `pool_pre_ping=True`, `pool_recycle=3600`.~~
2. ~~[0039](done/0039-restrict-cors-origins.md) — ограничить CORS через `CORS_ORIGINS` (fail-closed).~~
3. ~~[0040](0040-logging-decorators-and-stdout-stream.md) — переставить `@safe_api` внутрь, добавить `@functools.wraps`, перевести логи на `StreamHandler` (`stdout`/`stderr`).~~
4. ~~[0007](done/0007-sensible-logging.md) — писать в лог только операции и полезные данные (без 16 МБ тел) + `MAX_CONTENT_LENGTH` *(после [0040](0040-logging-decorators-and-stdout-stream.md))*.~~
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

## Исправления, валидация и окружение (по итогам аудита)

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

## Продуктовые фичи

23. [0086](0086-public-user-profile-endpoint.md) — добавить публичный профиль пользователя `GET /users/{username}`.
24. [0087](0087-article-edit-endpoint.md) — добавить редактирование статьи для главного автора.
25. [0005](0005-article-drafts.md) — добавить черновики статей.
26. [0003](0003-communities.md) — добавить сообщества.

---

## Опциональный бэклог оптимизаций (только по данным профайлера)

27. ~~[0032](done/0032-unify-db-single-query-existence.md) — унифицировать проверку существования в `src/db/` на одиночный `SELECT`.~~
28. ~~[0023](done/0023-consistent-reaction-counts.md) — считать лайки, дизлайки и рейтинг согласованно без повторных `COUNT(*)`.~~
29. ~~[0025](done/0025-avoid-triple-body-serialization.md) — убрать повторную JSON-сериализацию `body` и `preview` при публикации статьи.~~
30. ~~[0027](done/0027-optimize-user-get-rating.md) — перевести расчёт `user.get_rating` с выгрузки ID и `IN (...)` на SQL `JOIN` + `COUNT`.~~
