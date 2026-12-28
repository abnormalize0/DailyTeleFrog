# Сервер DailyTeleFrog

Бэкенд-сервер на Flask + SQLAlchemy + MySQL.

## Локальная установка

1. Перейдите в директорию `server/` и создайте виртуальное окружение:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r deployment/requirements.txt
```

> **Примечание:** для сборки `mysqlclient` вне Docker понадобятся системные пакеты разработки MySQL (`python3-dev`, `default-libmysqlclient-dev`, `build-essential`, `pkg-config` на Debian/Ubuntu).

## Конфигурация

Настройки задаются через переменные окружения (шаблон — `.env.example`). В Docker `Makefile` не передаёт `.env` целиком: `deployment/scoped_env.py` отбирает переменные строго по роли каждого контейнера:

- `db` — `MYSQL_ROOT_PASSWORD`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`;
- `init-db` — `MVP_DB_URL_PRODUCTION`;
- `server` — `MVP_DB_URL_PRODUCTION` и опционально `CORS_ORIGINS` (без `MYSQL_ROOT_PASSWORD` и тестовых параметров);
- `db-test` — `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE` (из `MYSQL_TEST_DATABASE`, при её отсутствии — из `MYSQL_DATABASE`) и `MYSQL_RANDOM_ROOT_PASSWORD=1` (без рабочего `MYSQL_ROOT_PASSWORD`);
- `server-test` — `MVP_DB_URL_TEST` и опционально `MVP_PATH` (без `MVP_DB_URL_PRODUCTION`, `MYSQL_*` и `CORS_ORIGINS`).

Назначение переменных:

- `MVP_DB_URL_PRODUCTION` — SQLAlchemy DB URL для продакшн-режима (например, схема `dailytelefrog`).
- `MVP_DB_URL_TEST` — SQLAlchemy DB URL для тестового режима и тестов. Должен указывать на отдельную тестовую схему с маркером `test` в имени (`test`, `*_test`, `test_*`, например `dailytelefrog_test`) и отличаться от `MVP_DB_URL_PRODUCTION` по серверу или схеме. Тестовые фикстуры проверяют оба условия (включая `SELECT DATABASE()`) до любого `drop_all`/`create_all` и работают в том числе при отсутствии `MVP_DB_URL_PRODUCTION` в `server-test` (а при непарсящейся `MVP_DB_URL_PRODUCTION` отказывают fail-closed).
- `MVP_PATH` — корень рабочей директории для e2e-тестов (внутри `server-test` — `/app`).
- `CORS_ORIGINS` — список разрешённых origin для CORS через запятую (например, `http://localhost:5173`). Если переменная не задана или пуста, CORS закрыт для всех внешних origin (fail-closed); при локальной разработке и деплое нужно явно прописать origin фронтенда в `.env`.
- `MYSQL_ROOT_PASSWORD`, `MYSQL_DATABASE`, `MYSQL_TEST_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` — параметры MySQL для Docker-контейнеров `mysql:1.0` (`db` использует `MYSQL_DATABASE` и `MYSQL_ROOT_PASSWORD`; `db-test` использует `MYSQL_TEST_DATABASE` и случайный root-пароль).

При локальном запуске вне Docker на `127.0.0.1` держите рабочую и тестовую схемы раздельными (`dailytelefrog` и `dailytelefrog_test`, предварительно создав обе схемы в локальном MySQL и выдав пользователю права на тестовую схему). Схема базы данных не создаётся через `start.py` — перед первым запуском инициализируйте рабочие таблицы идемпотентной командой `python3 -m app.db.init_db` (или `make init-db` / `make run` в Docker; тестовый набор пересоздаёт таблицы только в проверенной тестовой схеме).

## Запуск сервера

Из директории `server/` (при локальном запуске переменные из `.env` нужно предварительно экспортировать в shell, например `set -a; source .env; set +a`):

```bash
# Продакшн-запуск через WSGI-сервер Gunicorn (без --preload)
gunicorn --workers 4 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - --timeout 30 "app.api.wsgi:create_app()"

# Локальная отладка через dev-сервер Flask (слушает 127.0.0.1:5000)
python3 start.py                               # продакшн-режим (MVP_DB_URL_PRODUCTION)
python3 start.py -t                            # тестовый режим (MVP_DB_URL_TEST)
python3 start.py -t --working-directory <dir>  # перейти в <dir> перед запуском
```

## Docker

В директории `server/` команда `make` без аргументов выводит список всех доступных целей:

```bash
make build-os       # базовый образ (Python 3.12.3 multi-stage + прод-зависимости из requirements.txt)
make build-code     # продакшн-образ сервера (stage prod, non-root appuser, CMD Gunicorn, без тестовых пакетов, unit-тестов, start.py и .env)
make build-db       # образ MySQL (8.4.13 LTS)
make run            # с нуля поднять сеть, MySQL с volume mvp-mysql-data, проинициализировать схему и запустить сервер
make init-db        # идемпотентно создать таблицы БД с нуля (без pytest)
make stop           # остановить и удалить контейнеры server и db (данные в volume сохраняются)
make restart-server # пересобрать prod-образ и перезапустить контейнер server
```

Готовность сервера и подключения к MySQL проверяется через `GET /health` (`200 {"status": "ok"}`, при недоступности БД — `503`).

## Тестирование

Запуск обоих слоёв тестов (unit-тесты `app/` и e2e-тесты `tests/`) в Docker. Перед первым запуском должен быть собран базовый образ `make build-os`:

```bash
make test       # unit- и e2e-тесты; логи сервера копируются в test_logs/ даже при падении (при сбое копирования прежние логи сохраняются, а команда завершается с ошибкой)
make test-unit  # только unit-тесты
```

## Контроль качества (Quality Gate)

Детерминированная проверка стиля, строгой типизации, архитектурных границ, сложности, мёртвого кода, циклов импортов, парных тестов маршрутов и защиты конфигов/тестов запускается локально из `server/`:

```bash
make setup-dev             # однократно: создать .venv и установить dev-зависимости
./quality/install-hooks.sh # опционально: подключить pre-commit хук в ../.git/hooks/
make verify                # запустить полный Quality Gate (guard + все статические проверки)
```

При согласованной с пользователем правке защищённых конфигов, правил и скриптов `quality/` используется Human Gate `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"` с коммитом `changes/<slug>/approved_protected.json`, а для правок защищённых тестов групп 1–4 — `make approve-test-change CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"` с коммитом `changes/<slug>/approved_tests.json` пользователем ([decisions/0036-test-categories-and-approved-tests.md](decisions/0036-test-categories-and-approved-tests.md)). Все проверки работают в строгом режиме (`zero-tolerance`).

## Контракт API и OpenAPI

API-методы используют подход Contract-First на базе Pydantic v2 ([decisions/0025-native-pydantic-and-drop-options-schema.md](decisions/0025-native-pydantic-and-drop-options-schema.md)):

- Типизированные схемы запросов и ответов описаны в `app/api/schemas/`, контракты маршрутов — в `app/api/registry.py`.
- Машиночитаемая спецификация OpenAPI 3.1.0 хранится в `openapi.json` и отдаётся по `GET /openapi.json`.
- После изменения контрактов входов, выходов или маршрутов спецификацию нужно перегенерировать:

```bash
make openapi
```

Актуальность `openapi.json`, детерминированность сериализации и валидность `$ref` проверяются автоматически в `make verify` и `make test` (`tests/spec/contracts/test_openapi_contract.py`).
