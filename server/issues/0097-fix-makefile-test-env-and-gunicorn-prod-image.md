---
id: 0097
title: Починить Makefile (test-env/test), prod-образ Gunicorn и очистку lastpid.txt
areas: [deploy, infra, tests]
date: 2026-12-11
---

# 0097. Починить `Makefile` (`test-env`/`test`), `prod`-образ Gunicorn и очистку `lastpid.txt`

## Задача
Устранить операционные дефекты `Makefile`, `deployment/code_server.dockerfile` и `tests/conftest.py`, мешающие чистому запуску `make test`, параллельному использованию `make run` и `make test`, запуску в non-TTY CI и чистому старту `prod`-контейнера Gunicorn 27.

## Что известно
- `Makefile` (строки 69–71): `docker rm db-test --force` и `docker rm server-test --force` без `|| true` падают с кодом `1` на чистом хосте, когда контейнеров ещё нет (`docker network rm test-net --force` также требует Docker >= 25.0).
- `Makefile` (строки 77–83 vs 23–40): `test-env` пробрасывает `127.0.0.1:3306` и `127.0.0.1:5000` на хост и не убирает контейнеры после `make test`/`make test-unit`, хотя тесты выполняются через `docker exec` внутри `test-net`. Из-за этого `make test` и `make run` конфликтуют по портам.
- `Makefile` (строки 98, 106–107): безусловный флаг `-t` у `docker exec` падает в non-TTY средах (CI, пайпы); строка 109 хардкодит `server-test:/app/test_tmp` независимо от `MVP_PATH`.
- `deployment/code_server.dockerfile` (строки 8–18): Gunicorn 27.0.1 без `--no-control-socket` пытается создать `/app/.gunicorn/gunicorn.ctl` в каталоге `/app` (`root:root`), выдавая `PermissionError` при каждом старте; при этом `COPY --chown=appuser:appuser` даёт `appuser` права записи в исходный код (`src/`, `openapi.json`, `start.py`).
- `tests/conftest.py` (строки 53–60, 196–210): `WORKDIR/lastpid.txt` никогда не удаляется после штатной остановки тестового Gunicorn, поэтому при следующем запуске `pytest_sessionstart` посылает `SIGKILL` старому PID (риск убить чужой переиспользованный PID).
- Правки `Makefile` и `tests/conftest.py` требуют согласования `ALLOW_PROTECTED_PATHS` (и `ALLOW_TEST_CHANGES_PATHS` для `tests/conftest.py`).

## Готово, когда
- `make test-env` безопасно отрабатывает на чистом хосте (`|| true`), не публикует лишние хостовые порты `3306`/`5000`, не использует безусловный `-t` в `docker exec` и корректно копирует логи тестов.
- В `deployment/code_server.dockerfile` (`prod`) и `tests/conftest.py` передаётся `--no-control-socket` в Gunicorn, а код в `prod`-образе остаётся read-only для `appuser` (принадлежит `root:root`).
- В `tests/conftest.py` файл `lastpid.txt` удаляется в `finally` после штатной остановки тестового сервера.
- `make verify` (с согласованными белыми списками) и полный `make test` проходят.
