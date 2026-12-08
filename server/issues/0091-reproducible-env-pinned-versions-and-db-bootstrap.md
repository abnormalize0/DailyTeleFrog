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
