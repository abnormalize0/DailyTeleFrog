---
id: 0118
title: Подтянуть Makefile (test-env, restart-server), зафиксировать Werkzeug и очистить prod/dockerignore
areas: [deploy, infra]
date: 2026-12-14
---

# 0118. Подтянуть `Makefile` (`test-env`, `restart-server`), зафиксировать `Werkzeug` и очистить `prod`/`.dockerignore`

## Задача
Устранить оставшиеся операционные недочёты в `Makefile`, `deployment/requirements-base.txt`, `deployment/code_server.dockerfile` и `.dockerignore`.

## Что известно
- **`Makefile`:**
  - `test-env` (`:78-83`) собирает `mysql:1.0` и `code_server:test`, но не проверяет наличие базового образа `os_server:1.0` (в отличие от `make run`, `:32`), из-за чего на чистом хосте или после `docker image prune` команды `make test` / `make test-unit` падают.
  - `restart-server` (`:71-75`) удаляет работающий контейнер `server` **до** `docker build` (при ошибке сборки сервер остаётся остановленным), не запускает `$(MAKE) init-db` и не ждёт готовности `GET /health` (как это делает `make run`, `:53-65`).
- **`deployment/requirements-base.txt:3-7`:**
  - Пакет `Werkzeug` напрямую импортируется в `src/api/shared.py:19-25` (`_Int32Converter`, `HTTPException`), `src/api/decorators.py` и `src/api/validation.py`, но не зафиксирован в `requirements-base.txt` (`Flask==3.1.3` задаёт открытое `werkzeug>=3.1.0`; актуальная локальная версия — `Werkzeug==3.1.9`), что допускает дрейф версий между сборками вопреки `decisions/0027`.
- **`deployment/code_server.dockerfile` и `.dockerignore`:**
  - В stage `prod` (`code_server.dockerfile:23`) копируется `openapi.json`, хотя в рантайме `GET /openapi.json` (`src/api/routes/openapi.py:51`) собирает спецификацию в памяти (`build_openapi_spec()`) и файл с диска не читает (нужен только тестам в stage `test`, `:48`).
  - В stage `prod-src` (`code_server.dockerfile:8`) `rm -f /app/src/conftest.py` чистит только корневой `src/conftest.py`, но пропустил бы потенциальный вложенный `src/**/conftest.py` (надёжнее `find /app/src -name conftest.py -delete`).
  - `.dockerignore:13-24` не исключает `.import_linter_cache/` (присутствует в `server/`), `.vscode/`, `issues/`, `decisions/`, `quality/`, `tests/`, `docs/`, из-за чего лишние каталоги отправляются в Docker build context на каждой сборке.
- Правка `Makefile` защищена `quality/guard.py` (потребует `ALLOW_PROTECTED_PATHS`).

## Готово, когда
- `Makefile::test-env` при отсутствии `os_server:1.0` автоматически вызывает `$(MAKE) build-os`.
- `Makefile::restart-server` сначала собирает `code_server:1.0`, затем выполняет `$(MAKE) init-db`, пересоздаёт контейнер `server` и ждёт готовности `GET /health`.
- В `deployment/requirements-base.txt` зафиксирована точная версия `Werkzeug==...` (согласованная с `.venv` и `Flask==3.1.3`).
- Из stage `prod` в `deployment/code_server.dockerfile` убрано неиспользуемое копирование `openapi.json`, очистка `conftest.py` сделана рекурсивной; в `.dockerignore` добавлены `.import_linter_cache/`, `.vscode/`, `issues/`, `decisions/`, `quality/`, `tests/`, `docs/`.
- Пересобран `os_server:1.0`, `make verify` (с согласованным `ALLOW_PROTECTED_PATHS`) и полный `make test` проходят.
