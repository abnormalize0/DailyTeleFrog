# Команды разработки и запуска (`server/`)

## Локальное окружение и запуск сервера

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r deployment/requirements.txt
```

Конфигурация читается из `.env` в корне `server/` (шаблон — `.env.example`). В Docker `Makefile` запускает каждый контейнер через `deployment/scoped_env.py` строго с набором переменных его роли: `db` (`MYSQL_ROOT_PASSWORD`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`), `init-db` (`MVP_DB_URL_PRODUCTION`), `server` (`MVP_DB_URL_PRODUCTION`, опционально `CORS_ORIGINS`), `db-test` (`MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` из `MYSQL_TEST_DATABASE` и `MYSQL_RANDOM_ROOT_PASSWORD=1`) и `server-test` (`MVP_DB_URL_TEST`, опционально `MVP_PATH`). При локальном запуске вне Docker на `127.0.0.1` используйте раздельные схемы (`dailytelefrog` и `dailytelefrog_test`) и предварительно экспортируйте переменные в shell (например, `set -a; source .env; set +a`). Схема БД через `start.py` не создаётся — для первичной инициализации используйте `python3 -m app.db.init_db` (`make init-db` / `make run` в Docker; тестовый набор пересоздаёт таблицы только в проверенной тестовой схеме).

```bash
# Продакшн-запуск через Gunicorn (без --preload; см. decisions/0023-gunicorn-wsgi-server.md)
gunicorn --workers 4 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - --timeout 30 "app.api.wsgi:create_app()"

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
docker exec -w /app -t server-test python3 -m pytest app -v                             # группа 5: внутренние unit-тесты
docker exec -w /app -t server-test python3 -m pytest tests -v                           # группы 1–4: spec, security, infra, quality
make test-category CATEGORY=spec                                                        # одна категория (spec|security|infra|perf|quality|internal)
make test-cov                                                                           # полный прогон с coverage.py (branch=true) и проверкой порогов Tier 1/2/3
make mutate                                                                             # мутационное тестирование ядра на unit-тестах app/ (параллельно, mutmut 3.10)
make mutate TARGET="app.request_status.*"                                               # точечный прогон одного модуля на app/ (пример: app.db.article_feed.*)
make mutate-e2e                                                                         # прогон неубитых в Прогоне 1 (mutants/) мутантов на tests/{spec,infra,quality} (--max-children 1)
make mutate-e2e TARGET="app.api.routes.articles.*"                                      # точечный прогон маршрута/HTTP-слоя на tests/{spec,infra,quality} без тестов гонок
make mutate-e2e TARGET="app.api.*" SKIP_KILLED=1                                        # точечный прогон по маске с пропуском мутантов, уже убитых в Прогоне 1 (mutants/)
docker exec -w /app -t server-test python3 -m pytest tests -v -k test_auth_login_post   # один тест
docker exec -w /app -t server-test python3 -m pytest tests --collect-only -q            # список тестов
docker exec -w /app -t server-test python3 -m pytest tests -v -k "not test_users"       # фильтр
docker cp ./app/. server-test:/app/app/                                                 # обновить код в контейнере
docker cp ./tests/. server-test:/app/tests/                                             # обновить тесты в контейнере
```

## Устройство тестовых категорий (см. `decisions/0036-test-categories-and-approved-tests.md`)
- **Защита БД (`app/tests/db_guard.py`):** обе фикстуры `db_engine`, а также `commit_rows` (`app/conftest.py`, `tests/conftest.py`) и `server` (`tests/conftest.py`) до любого `drop_all`/`create_all` проверяют, что `MVP_DB_URL_TEST` и фактическая схема MySQL (`SELECT DATABASE()`) помечены как тестовые (`test`, `*_test`, `test_*`), а при заданной `MVP_DB_URL_PRODUCTION` цель `(сервер, схема)` не совпадает с рабочей независимо от учётных данных и алиасов `localhost`/`127.0.0.1`/`::1` (непарсящаяся `MVP_DB_URL_PRODUCTION` отклоняется fail-closed).
- **Группа 1 — `spec` (`tests/spec/{routes,contracts}/`, защищена):** e2e-тесты маршрутов API (быстрый in-process WSGI-сервер `werkzeug` с очисткой таблиц `TRUNCATE` в `tests/spec/routes/conftest.py`, совместим с `coverage.py` и `mutmut`) и контрактные тесты OpenAPI/CORS/схемы БД (без сервера).
- **Группа 2 — `security` (`tests/security/{e2e,db}/`, защищена):** атомарность и конкурентность (`e2e/` с реальным многоворкерным Gunicorn) и согласованные чтения / гонки реакций (`db/` на прямой MySQL без сервера).
- **Группа 3 — `infra` (`tests/infra/{perf,ops}/`, защищена):** планы `EXPLAIN`, `O(1)` SQL, сериализация (`perf/`) и окружение (`db_guard`, `wsgi`, `init_db`, `engine_init`, `start` в `ops/`).
- **Группа 4 — `quality` (`tests/quality/`, `quality/tests/`, защищена):** статическая проверка транзакций, `__all__`-экспорты, контракт `tests/helpers.py`, скрипты `quality/` и `deployment/scoped_env.py`; быстрая часть без БД запускается в `make verify`.
- **Группа 5 — `internal` (`app/**/tests/`, свободно редактируема):** внутренние unit-тесты реализации рядом с модулями (MySQL через откатываемую `session` из `app/conftest.py`).
- **Одобрение правок групп 1–4:** только пользователь запускает `make approve-test-change CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"` и коммитит `changes/<slug>/approved_tests.json`.
- **Одобрение правок защищённых конфигов, правил и `quality/`:** только пользователь запускает `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"` и коммитит `changes/<slug>/approved_protected.json`.
- **Отпечаток состояния для ревью (`target_fingerprint`):** `make fingerprint` (по умолчанию `MODE=diff_review`, опционально `BASE=<ref>`) или `make fingerprint MODE=spec_review CHANGE=<slug>` — работает без внешнего `PYTHONPATH`.
- `app` и `tests` запускаются раздельно. Для файлов тестов обязателен префикс `test_` и уникальные имена внутри `app/` и внутри `tests/` (в тестовых папках нет `__init__.py`).
- **Логи тестов (`test_logs/`):** `make test` пытается скопировать `${MVP_PATH:-/app}/test_tmp` во временный каталог рядом с `test_logs/` (можно переопределить через `TEST_LOGS_DIR`) и после падения тестов. Предыдущий комплект логов заменяется только после успешного `docker cp`; ошибка копирования сохраняет прежние логи и завершает `make test` с ненулевым кодом.
