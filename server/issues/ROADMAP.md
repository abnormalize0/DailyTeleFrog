# Порядок решения задач бэкенда

Рекомендуемый порядок выполнения открытых задач из `issues/`.

---

## Ближайшие реальные фиксы (малые и важные)

1. [0067](0067-nested-json-recursion-and-nan-rejection.md) — сделать `_contains_nul` итеративным, запретить `NaN`/`Infinity` (`allow_nan=False`) и возвращать `422` при превышении глубины JSON.
2. [0071](0071-integrity-error-mysql-code-and-silent-fallbacks.md) — проверять MySQL-код `1062` в `add_if_missing`/`add_tags` и исправить `get_user_data` при `requested_data=[]` для несуществующего пользователя.

---

## Продакшн-инфраструктура

3. [0037](0037-sqlalchemy-pool-and-engine-init.md) — явная `init_db(url)` на старте + `pool_pre_ping=True`, `pool_recycle=3600`.
4. [0039](0039-restrict-cors-origins.md) — ограничить CORS через `CORS_ORIGINS` (fail-closed).
5. [0040](0040-logging-decorators-and-stdout-stream.md) — переставить `@safe_api` внутрь, добавить `@functools.wraps`, перевести логи на `StreamHandler` (`stdout`/`stderr`).
6. [0007](0007-sensible-logging.md) — писать в лог только операции и полезные данные (без 16 МБ тел) + `MAX_CONTENT_LENGTH` *(после [0040](0040-logging-decorators-and-stdout-stream.md))*.
7. [0036](0036-gunicorn-wsgi-server.md) — перевести продакшн и e2e-тесты на WSGI-сервер Gunicorn *(опирается на `0037`, `0039`, `0040`, `0041`)*.
8. [0038](0038-docker-secrets-and-pinned-requirements.md) — убрать секреты из Docker-образов, добавить `.dockerignore`, зафиксировать версии и разделить `requirements.txt` / `requirements-dev.txt`.

---

## БД и API для клиента

9. [0024](0024-sql-pagination-and-tie-breaker.md) — перенести пагинацию ленты в SQL (`LIMIT`/`OFFSET`) и добавить вторичный ключ сортировки.
10. [0022](0022-avoid-full-row-fetches.md) — убрать лишние полные вычитки `Article`/`User` и перевести сборку ленты на пакетные запросы.
11. [0074](0074-db-composite-indexes-and-is-deleted-default.md) — добавить составные индексы БД (`comments`, `articles`) и `server_default=false()` для `is_deleted`.
12. [0076](0076-remove-legacy-api-validation-layer.md) — удалить legacy-слой валидации (`legacy_schema.py` и обёртки `shared.py`/`api_info.py`) и перевести `test_shared.py`.
13. [0026](0026-enrich-article-comments-tree.md) — отдавать метаданные и реакции комментариев сразу в `GET /articles/{id}`.
14. [0015](0015-subscriptions-blacklists-rest-endpoints.md) — вынести подписки и блокировки в отдельные REST-эндпоинты с поддержкой снятия.
15. [0046](0046-comment-delete-permissions.md) — запретить удаление своего комментария и разрешить удаление автору статьи *(после принятия `decisions/0016`)*.

---

## Продуктовые фичи

16. [0005](0005-article-drafts.md) — добавить черновики статей.
17. [0003](0003-communities.md) — добавить сообщества.

---

## Опциональный бэклог оптимизаций (только по данным профайлера)

18. [0032](0032-unify-db-single-query-existence.md) — унифицировать проверку существования в `src/db/` на одиночный `SELECT`.
19. [0023](0023-consistent-reaction-counts.md) — считать лайки, дизлайки и рейтинг согласованно без повторных `COUNT(*)`.
20. [0025](0025-avoid-triple-body-serialization.md) — убрать повторную JSON-сериализацию `body` и `preview` при публикации статьи.
21. [0027](0027-optimize-user-get-rating.md) — перевести расчёт `user.get_rating` с выгрузки ID и `IN (...)` на SQL `JOIN` + `COUNT`.
