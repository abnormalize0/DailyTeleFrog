---
id: 0091
title: Зафиксировать версии всех утилит и сделать поднятие БД и окружения с нуля
areas: [deploy, db, api, tests]
date: 2026-12-08
---

# 0091. Зафиксировать версии всех утилит и сделать поднятие БД и окружения с нуля

## Задача
Обеспечить полную воспроизводимость окружения и рабочий запуск сервера и БД с нуля одной командой:
1. Зафиксировать и выровнять версии всех пакетов, базовых образов и системных/dev-утилит между продакшном, Docker-тестами и локальным Quality Gate (включая `SQLAlchemy` и Python).
2. Реализовать создание схемы БД и поднятие всего окружения с нуля (`make run` / `init-db`), не полагаясь на тестовые фикстуры pytest, добавить персистентность данных MySQL, ожидание готовности БД, healthcheck-эндпоинт и нормальный запуск продакшн-контейнера.

## Что известно
- **Разъезд и незафиксированные версии:**
  - `deployment/requirements.txt` (прод и Docker-тесты на `ubuntu:22.04` / Python 3.10) фиксирует `SQLAlchemy==2.0.59`, а `deployment/requirements-dev.txt` (локальный `make verify` / `mypy` на Python 3.12) — `SQLAlchemy==2.1.9` со ссылкой на удалённый `quality/quality_baseline.json`. Статический анализ проверяет код против более новой минорной версии, чем рантайм.
  - В `deployment/os_server.dockerfile` системные пакеты (`python3`, `python3-pip`, `python3-dev`, `default-libmysqlclient-dev`, `build-essential`, `pkg-config`) ставятся без фиксации версий, базовый образ `ubuntu:22.04` не прибит к конкретной версии/digest (и сборочные зависимости остаются в прод-слое вместе с apt-кэшем).
- **Нет поднятия БД и рабочего окружения с нуля:**
  - В `Makefile` (`run`) нет инициализации таблиц БД — `scheme.Base.metadata.create_all` вызывается только в `src/conftest.py` и `tests/conftest.py`, отдельной CLI-команды или `make init-db` нет.
  - В `make run` контейнер `mysql:1.0` запускается без Docker volume (`docker rm db` стирает данные), `docker network create mvp-net` падает при повторном запуске, а `server` стартует сразу без ожидания TCP-готовности MySQL (в отличие от `make test-env`).
  - В `deployment/code_server.dockerfile` продакшн-stage `prod` работает от `root` и имеет `CMD ["sleep", "infinity"]` вместо Gunicorn.
  - В API нет лёгкого healthcheck-эндпоинта (например, `GET /health`), проверяющего готовность приложения и подключения к БД.
- Перед реализацией провести короткий grill: целевая версия Python/Ubuntu (`ubuntu:24.04` + Python 3.12 + единый `SQLAlchemy` vs выравнивание `requirements-dev.txt` на `2.0.59`), фиксация системных/Docker-версий, формат `init-db` (отдельный скрипт / флаг / `make init-db`), контракт `GET /health` (и его регистрация в OpenAPI) и согласование `ALLOW_PROTECTED_PATHS` для `Makefile` и `deployment/requirements-dev.txt`.

## Готово, когда
- Решение зафиксировано в `decisions/` (при обновлении базового образа/стека и контракта `/health`).
- Версии всех runtime-, test-, dev-зависимостей и утилит (включая `SQLAlchemy`, Python и Docker-образы/пакеты) строго зафиксированы и синхронизированы между `requirements.txt`, `requirements-test.txt`, `requirements-dev.txt` и `deployment/*.dockerfile`; удалены устаревшие упоминания `quality_baseline.json`.
- Реализован идемпотентный механизм инициализации схемы БД с нуля (`Base.metadata.create_all`, работающий на чистой БД без pytest), добавлен `GET /health` с проверкой БД (зарегистрирован в `registry.py`, перегенерирован `openapi.json`, есть e2e-тест).
- `make run` (или `docker compose` — по итогам grill) воспроизводимо поднимает чистое окружение с нуля (сеть, MySQL с volume, ожидание готовности, инициализация схемы БД, Gunicorn в `prod`-образе от non-root пользователя с настоящим `CMD`), а повторный запуск не падает.
- `README.md` и `docs/dev-commands.md` обновлены; `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0091-reproducible-env-pinned-versions-and-db-bootstrap`
- **Что сделано:**
  - Переведён базовый образ `deployment/os_server.dockerfile` на multi-stage сборку `python:3.12.3-slim-bookworm` (сборочные зависимости `build-essential`/`default-libmysqlclient-dev`/`pkg-config` остаются в `builder`, в `runtime` попадают только `libmariadb3` и `/opt/venv` без apt-кэша).
  - Выровнены и зафиксированы версии зависимостей между `deployment/requirements.txt`, `deployment/requirements-test.txt` и `deployment/requirements-dev.txt` (`SQLAlchemy==2.1.9`, `gunicorn==27.0.1`), удалены устаревшие ссылки на `quality_baseline.json`, обновлены `target-version = "py312"` и `python_version = "3.12"` в `pyproject.toml` (с отключением `UP042`/`UP047` для сохранения совместимости старых файлов и тестов).
  - В `deployment/code_server.dockerfile` stage `prod` переведён на непривилегированного пользователя `appuser` со штатным `CMD` Gunicorn (без `--preload`, по `decisions/0023`).
  - Реализован идемпотентный CLI-модуль инициализации схемы БД с нуля `src/db/init_db.py` (`python3 -m src.db.init_db [--mode production|test]`) и unit-тесты `src/db/tests/test_init_db.py`.
  - Добавлены `ErrorType.ServiceUnavailable` (`503`, `/errors/service-unavailable`), проверка БД `src/db/health.py::check_connection`, эндпоинт `GET /health` (`src/api/routes/health.py`, `src/api/schemas/health.py`), unit-тесты (`src/db/tests/test_db_health.py`, `src/api/tests/test_api_health.py`), e2e-тест (`tests/routes/test_health.py`), обновлён `src/api/tests/test_api_errors.py` и перегенерирован `openapi.json`.
  - Обновлён `Makefile`: `make run` идемпотентно собирает отсутствующие образы, создаёт сеть `mvp-net`, поднимает MySQL с volume `mvp-mysql-data`, ждёт TCP-готовности БД, вызывает `make init-db` и запускает `server`; добавлены `make init-db` и `make stop`, обновлён `make restart-server`.
  - Зафиксирован ADR `decisions/0027-reproducible-env-db-bootstrap-and-healthcheck.md`, обновлены `README.md` и `docs/dev-commands.md`.
- **Причины и решения:**
  - Единый Python 3.12.3 и `SQLAlchemy==2.1.9` устранили расхождение между локальным Quality Gate и Docker-рантаймом.
  - Инициализация схемы вынесена в отдельный `src.db.init_db` (а не в `wsgi.create_app()`), чтобы исключить гонку DDL между 4 воркерами Gunicorn при `fork`.
  - Для `GET /health` при недоступности БД введён `503 ServiceUnavailable` (RFC 9457), чтобы оркестраторы отличали неготовность БД от `500 UnexpectedError`. При возврате позже к `code_server.dockerfile` стоит выдать `appuser` права на `/app` (или добавить `--no-control-socket` в `CMD` Gunicorn), чтобы убрать нефатальное предупреждение `PermissionError` для `/app/.gunicorn/gunicorn.ctl`.
