---
id: 0038
title: Убрать секреты из Docker-образов и зафиксировать зависимости
areas: [deploy]
date: 2026-11-23
---

# 0038. Убрать секреты из Docker-образов и зафиксировать зависимости

## Проблема
В Docker-образах сервера и MySQL зашиваются секреты и пустые переменные сборки, а зависимости Python не зафиксированы по версиям и смешивают прод- и dev-пакеты.

## Как возникает и к чему приводит
- *Как возникает:*
  - `deployment/code_server.dockerfile` содержит `COPY .env /app/.env`, хотя `Makefile` передаёт `--env-file .env` при `docker run`; при этом отсутствует `.dockerignore`;
  - `deployment/code_mysql.dockerfile` содержит 4 строки `ENV MYSQL_*=${MYSQL_*}` без `ARG`;
  - `deployment/requirements.txt` перечисляет пакеты без версий (`==`) и включает тестовые пакеты (`pytest`, `requests`), хотя `deployment/requirements-dev.txt` уже выделен и содержит пины `==`.
- *Негативный эффект:*
  - файл `.env` с секретами и паролями попадает прямо в слой образа `code_server`;
  - в контекст сборки Docker попадают лишние файлы (`test_logs/`, `test_tmp/`, `log/`, `.env`, `.git/`);
  - в `code_mysql.dockerfile` зашиваются пустые переменные `MYSQL_*`;
  - сборки невоспроизводимы из-за незафиксированных версий, а тестовые пакеты едут в прод-образ.

## Желаемое поведение
- Удалить `COPY .env /app/.env` из `deployment/code_server.dockerfile` и добавить `.dockerignore` (исключить `.env`, `test_logs/`, `test_tmp/`, `log/`, `__pycache__/`, `.git/`).
- Удалить 4 строки `ENV MYSQL_*=${MYSQL_*}` из `deployment/code_mysql.dockerfile`.
- Зафиксировать точные версии (`==`) в `deployment/requirements.txt` (только прод runtime, без `pytest` и `requests`) и синхронизировать `deployment/requirements-dev.txt` (`-r requirements.txt` + dev-пакеты).
- Перевести `deployment/os_server.dockerfile` / `deployment/code_server.dockerfile` и `Makefile` на multi-stage сборку: прод-образ ставит только `requirements.txt`, а тестовый stage доустанавливает `requirements-dev.txt`.

## Готово, когда
- В собранном прод-образе отсутствуют `.env`, `pytest`, `requests` и `black`.
- В `deployment/code_mysql.dockerfile` нет пустых `ENV MYSQL_*`.
- Версии пакетов зафиксированы через `==`.
- `make build-os`, `make build-code`, `make build-db` и полный `make test` проходят.

## Итог

- **Ветка:** `issue-0038-docker-secrets-and-pinned-requirements`
- **Что сделано:**
  - Создан `.dockerignore` (исключены `.env`, `.env.*`, `log/`, `test_logs/`, `test_tmp/`, `db/`, `backup/`, `__pycache__/`, `*.py[cod]`, `.venv/`, `venv/`, кэши инструментов Quality Gate, `.git/`, `.agents/`); в `.gitignore` добавлено `!.dockerignore`.
  - Из `deployment/code_mysql.dockerfile` удалены 4 пустые строки `ENV MYSQL_*=${MYSQL_*}`.
  - Зафиксированы прод-зависимости через `==` в `deployment/requirements.txt` (`Flask==3.1.3`, `Flask-Cors==6.0.5`, `SQLAlchemy==2.0.59`, `mysqlclient==2.1.1`, `pydantic==2.14.4`, `gunicorn==27.0.1`), убраны `pytest`, `requests` и `python-dotenv`; в `deployment/os_server.dockerfile` добавлен `--no-cache-dir`.
  - Выделен `deployment/requirements-test.txt` (`pytest==9.2.0`, `requests==2.34.2`, `python-dotenv==1.2.4`) для тестового Docker-stage; в `deployment/requirements-dev.txt` добавлено пояснение о синхронизации версий и отличии `SQLAlchemy`.
  - `deployment/code_server.dockerfile` переведён на multi-stage (`prod` без `.env` и тестовых пакетов; `test` с установкой `requirements-test.txt` до `COPY src` для сохранения кэша `pip`); `Makefile` обновлён на `--target prod` (`code_server:1.0`) и `--target test` (`code_server:test`).
  - Синхронизированы `README.md` и `docs/dev-commands.md`.
- **Причины и решения:**
  - Тестовые пакеты вынесены в отдельный `deployment/requirements-test.txt`, а не через `-r requirements.txt` в `requirements-dev.txt`, чтобы локальный `make setup-dev` не требовал системного `default-libmysqlclient-dev`, а тестовый контейнер `code_server:test` не тащил линтеры (`black`/`ruff`/`mypy`/`vulture`).
  - `SQLAlchemy` в `requirements.txt` зафиксирован на `2.0.59` (верхняя ветка для Python 3.10 в `ubuntu:22.04`), тогда как в `requirements-dev.txt` сохранён `2.1.9` для воспроизводимости `quality/quality_baseline.json` на Python 3.12; при будущем переходе `os_server.dockerfile` на `ubuntu:24.04` (Python 3.12) версии стоит выровнять.
  - `python-dotenv` перенесён в `requirements-test.txt`, так как в коде он используется только в `src/conftest.py` и `tests/conftest.py`, а в Docker переменные передаются через `--env-file .env`.
