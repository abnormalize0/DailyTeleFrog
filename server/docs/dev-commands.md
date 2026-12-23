# Команды разработки и запуска (`server/`)

## Локальное окружение и запуск сервера

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r deployment/requirements.txt
```

Конфигурация читается из `.env` в корне `server/` (шаблон — `.env.example`). В Docker `Makefile` запускает каждый контейнер через `deployment/scoped_env.py` строго с набором переменных его роли: `db` (`MYSQL_ROOT_PASSWORD`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`), `init-db` (`MVP_DB_URL_PRODUCTION`), `server` (`MVP_DB_URL_PRODUCTION`, опционально `CORS_ORIGINS`), `db-test` (`MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` из `MYSQL_TEST_DATABASE` и `MYSQL_RANDOM_ROOT_PASSWORD=1`) и `server-test` (`MVP_DB_URL_TEST`, опционально `MVP_PATH`). При локальном запуске вне Docker на `127.0.0.1` используйте раздельные схемы (`dailytelefrog` и `dailytelefrog_test`) и предварительно экспортируйте переменные в shell (например, `set -a; source .env; set +a`). Схема БД через `start.py` не создаётся — для первичной инициализации используйте `python3 -m src.db.init_db` (`make init-db` / `make run` в Docker; тестовый набор пересоздаёт таблицы только в проверенной тестовой схеме).

```bash
# Продакшн-запуск через Gunicorn (без --preload; см. decisions/0023-gunicorn-wsgi-server.md)
gunicorn --workers 4 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - --timeout 30 "src.api.wsgi:create_app()"

# Локальная отладка (слушает только 127.0.0.1:5000)
python3 start.py                                    # продакшн-режим (MVP_DB_URL_PRODUCTION)
python3 start.py -t                                 # тестовый режим (MVP_DB_URL_TEST)
python3 start.py -t --working-directory <dir>       # перейти в <dir> перед запуском
```

## Сборка Docker и запуск тестов

`make` без аргументов выводит список всех целей. Порядок сборки важен: `code_server.dockerfile` (multi-stage: `prod` → `code_server:1.0` от `appuser` с `CMD` Gunicorn, `test` → `code_server:test` с `deployment/requirements-test.txt`) начинается с `FROM ${OS_IMAGE}` (по умолчанию `os_server:1.0` на базе `python:3.12.3-slim-bookworm`), поэтому сначала собирается `make build-os`, затем `make build-code` (или `make test`). Команда `make run` идемпотентно поднимает сеть `mvp-net`, MySQL с персистентным volume `mvp-mysql-data`, ждёт TCP-готовности БД, вызывает `make init-db` и запускает сервер (проверка готовности — `GET /health`, остановка — `make stop`). При обновлении с версии до `0143` существующий контейнер `db` сохраняет прежнее окружение до пересоздания — выполните разово `make stop && make run` (данные в `mvp-mysql-data` сохранятся).

Предварительная настройка локального Quality Gate:
```bash
make setup-dev
```

Выборочный запуск pytest внутри запущенного контейнера `server-test` (после `make test-env`, `make test-unit` или `make test`):
```bash
docker exec -w /app -t server-test python3 -m pytest src -v                             # все unit-тесты
docker exec -w /app -t server-test python3 -m pytest tests -v                           # все e2e-тесты
docker exec -w /app -t server-test python3 -m pytest tests -v -k test_auth_login_post   # один тест
docker exec -w /app -t server-test python3 -m pytest tests --collect-only -q            # список тестов
docker exec -w /app -t server-test python3 -m pytest tests -v -k "not test_users"       # фильтр
docker cp ./src/. server-test:/app/src/                                                 # обновить код в контейнере
docker cp ./tests/. server-test:/app/tests/                                             # обновить e2e-тесты в контейнере
```

## Устройство тестовых слоёв
- **Защита БД (`src/tests/db_guard.py`):** обе фикстуры `db_engine`, а также `commit_rows` (`src/conftest.py`) и `server` (`tests/conftest.py`) до любого `drop_all`/`create_all` проверяют, что `MVP_DB_URL_TEST` и фактическая схема MySQL (`SELECT DATABASE()`) помечены как тестовые (`test`, `*_test`, `test_*`), а при заданной `MVP_DB_URL_PRODUCTION` цель `(сервер, схема)` не совпадает с рабочей независимо от учётных данных и алиасов `localhost`/`127.0.0.1`/`::1` (непарсящаяся `MVP_DB_URL_PRODUCTION` отклоняется fail-closed).
- **Unit-тесты** (`src/**/tests/`): вызывают функции напрямую без HTTP; тесты с БД используют `session` из `src/conftest.py` с откатом транзакции.
- **E2E-тесты** (`tests/routes/`): fixture `server` из `tests/conftest.py` пересоздаёт таблицы из `scheme.Base.metadata` через `reset_test_schema`, запускает Gunicorn (`src.api.wsgi:create_app(server_mode='test')`) и общается с ним по HTTP через `requests`.
- `src` и `tests` запускаются раздельно, чтобы `autouse`-фикстуры `tests/conftest.py` не срабатывали на unit-тестах. Для файлов тестов обязателен префикс `test_` и уникальные имена (в тестовых папках нет `__init__.py`).
- **Логи тестов (`test_logs/`):** `make test` пытается скопировать `${MVP_PATH:-/app}/test_tmp` во временный каталог рядом с `test_logs/` (можно переопределить через `TEST_LOGS_DIR`) и после падения тестов. Предыдущий комплект логов заменяется только после успешного `docker cp`; ошибка копирования сохраняет прежние логи и завершает `make test` с ненулевым кодом.
