---
id: 0027
title: Воспроизводимое окружение на Python 3.12, инициализация БД с нуля и healthcheck GET /health
status: accepted
implementation: done
scope: [backend]
areas: [deploy, db, api, tests]
files: [server/deployment/os_server.dockerfile, server/deployment/code_server.dockerfile, server/deployment/requirements.txt, server/deployment/requirements-dev.txt, server/pyproject.toml, server/Makefile, server/src/db/init_db.py, server/src/db/health.py, server/src/request_status.py, server/src/api/errors.py, server/src/api/schemas/health.py, server/src/api/routes/health.py, server/openapi.json]
date: 2026-12-08
updated: 2026-12-08
superseded_by:
supersedes:
---

# 0027. Воспроизводимое окружение на Python 3.12, инициализация БД с нуля и healthcheck GET /health

## Правило для агента
Все слои (`deployment/requirements*.txt`, `deployment/os_server.dockerfile`, локальный Quality Gate в `pyproject.toml`) используют единый Python 3.12 (`3.12.3-slim-bookworm` в Docker) и единую версию `SQLAlchemy`. Инициализация схемы БД выполняется идемпотентным CLI `python3 -m src.db.init_db` (`make init-db`), а не в `wsgi.create_app()`. Для проверки готовности используется `GET /health` (`200 {"status": "ok"}`, при сбое БД — `503 /errors/service-unavailable`).

## Контекст
Ранее прод/тестовый Docker-образ собирался поверх `ubuntu:22.04` (Python 3.10) с `SQLAlchemy==2.0.59`, сборочными компиляторами и apt-кэшем в финальном слое, тогда как локальный Quality Gate (`mypy`/`ruff`) работал на Python 3.12 с `SQLAlchemy==2.1.9`. Кроме того, `make run` не создавал таблицы БД (схема создавалась только в фикстурах pytest), не использовал volume для MySQL, падал при повторном запуске и запускал прод-контейнер от `root` с `CMD ["sleep", "infinity"]`. В API отсутствовал healthcheck-эндпоинт.

## Решение
1. **Единый стек и multi-stage Docker-образы:**
   - `deployment/os_server.dockerfile` переведён на multi-stage сборку на `python:3.12.3-slim-bookworm`: компиляция `mysqlclient` и установка `requirements.txt` в `/opt/venv` выполняются в `builder`, в `runtime` попадают только `libmariadb3` и `/opt/venv`.
   - Версии пакетов синхронизированы между `requirements.txt`, `requirements-test.txt` и `requirements-dev.txt` (включая `SQLAlchemy==2.1.9` и `gunicorn==27.0.1`); в `pyproject.toml` выставлены `py312` / `3.12`.
   - В `deployment/code_server.dockerfile` stage `prod` работает от непривилегированного пользователя `appuser` и содержит штатный `CMD` с Gunicorn (без `--preload`, см. `decisions/0023-gunicorn-wsgi-server.md`).
2. **Идемпотентная инициализация БД (`src/db/init_db.py`, `make init-db`):**
   - Отдельный CLI-модуль `python3 -m src.db.init_db [--mode production|test]` вызывает `scheme.Base.metadata.create_all(engine)` без зависимости от pytest и не конкурирует за DDL между воркерами Gunicorn при старте.
3. **Идемпотентный запуск окружения (`Makefile`):**
   - `make run` собирает отсутствующие образы, идемпотентно создаёт сеть `mvp-net`, поднимает MySQL с именованным volume `mvp-mysql-data`, ждёт TCP-готовности БД, выполняет `make init-db` и запускает `server`. Добавлена цель `make stop`.
4. **Контракт `GET /health`:**
   - Добавлен `ErrorType.ServiceUnavailable` (`503`, `/errors/service-unavailable`, Problem Details RFC 9457).
   - `GET /health` (`auth="none"`) выполняет `SELECT 1` в MySQL (`src/db/health.py::check_connection`): отвечает `200 {"status": "ok"}` при готовности или `503 /errors/service-unavailable` при недоступности БД. Зарегистрирован в `registry.py` и `openapi.json`.

## Почему
Единая версия Python и `SQLAlchemy` убирает расхождение между статической проверкой типов и рантаймом. Multi-stage сборка и non-root пользователь повышают безопасность и уменьшают размер образа. Вынос `init-db` в отдельный CLI исключает гонки DDL при `fork` воркеров Gunicorn, а `503 ServiceUnavailable` в `GET /health` позволяет оркестраторам отличать неготовность БД от программной ошибки `500`.

## Варианты

### Вариант A (выбран): Python 3.12 + multi-stage + чистый `Makefile` + `src.db.init_db` + `503` в `GET /health`
- Плюсы: полное совпадение локального Quality Gate и Docker; минимальное число новых сущностей (без `docker compose`); чистый `prod`-образ; стандартная семантика `503` для healthcheck.
- Минусы: требуется одноразовая пересборка `os_server:1.0` и добавление нового `ErrorType`.

### Вариант B: Остаться на `ubuntu:22.04` (Python 3.10) и `SQLAlchemy==2.0.59`, перевести запуск на `docker compose`
- Плюсы: декларативный `compose.yml` с `depends_on`.
- Минусы: сохраняется рассинхрон Python 3.10 vs 3.12; появляются два механизма оркестрации (`compose` для `run` и `docker` для `test-env`).
- Почему не выбран: усложняет инфраструктуру без выгоды на текущем этапе MVP.

## Последствия
- После обновления требуется однократно пересобрать `os_server:1.0` (`make build-os`).
- Клиент и мониторинг могут проверять доступность бэкенда через `GET /health`.

## Условия пересмотра
- Появление Alembic-миграций заменит вызов `Base.metadata.create_all` в `init-db` на `alembic upgrade head`.
- Рост числа сервисов (Redis, воркеры, reverse proxy) станет поводом перейти на `docker compose`.
