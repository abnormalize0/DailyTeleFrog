---
id: 0023
title: WSGI-сервер Gunicorn для продакшна и e2e-тестов
status: accepted
implementation: done
scope: [backend]
areas: [api, deploy, tests]
files: [server/deployment/requirements.txt, server/deployment/code_server.dockerfile, server/src/api/wsgi.py, server/src/api/api.py, server/src/api/shared.py, server/src/log.py, server/start.py, server/Makefile, server/tests/conftest.py, server/pyproject.toml]
date: 2026-12-07
updated: 2026-12-14
superseded_by:
supersedes:
---

# 0023. WSGI-сервер Gunicorn для продакшна и e2e-тестов

## Правило для агента
Запускай сервер в продакшне (`CMD` образа `prod` в `deployment/code_server.dockerfile`, см. [0027](0027-reproducible-env-db-bootstrap-and-healthcheck.md)) и e2e-тестах (`tests/conftest.py`) через Gunicorn и фабрику `src.api.wsgi:create_app`. Не добавляй флаг `--preload` без `post_fork`-хука с `engine.dispose()`, иначе пул соединений SQLAlchemy разделится между форкнутыми воркерами. Для локальной отладки `start.py` слушает только `127.0.0.1:5000`.

## Контекст
До этого изменения `Makefile` (`RUN_SERVER`) и `tests/conftest.py` запускали Flask через `start.py` → `app.run(host="0.0.0.0", port=5000)` (встроенный dev-сервер Werkzeug). Dev-сервер не предназначен для продакшна: он не управляет пулом процессов-воркеров и таймаутами, а при параллельных запросах `POST /auth/login` (PBKDF2-HMAC-SHA256 на 600 000 итераций) один Python-процесс с потоками упирается в GIL.

## Решение
1. **Зависимость:** добавлена внешняя библиотека `gunicorn` в `server/deployment/requirements.txt`. Обоснование: стандартная библиотека Python (`wsgiref.simple_server`) является однопоточным эталонным сервером и не подходит для продакшна; Gunicorn — зрелый стандартный WSGI-сервер для Flask в Linux/Docker без дополнительных системных зависимостей (чистый Python, работает поверх `fork`/POSIX).
2. **WSGI-фабрика `src/api/wsgi.py::create_app(server_mode="production")`:**
   - настраивает потоковый логгер API (`stdout`) через общую функцию `src/log.py::setup_api_logger()`;
   - перечитывает `CORS_ORIGINS` и применяет fail-closed конфигурацию CORS через `shared.configure_cors(...)`;
   - читает `MVP_DB_URL_PRODUCTION` или `MVP_DB_URL_TEST` и явно инициализирует пул соединений через `shared.init_db(url)`;
   - регистрирует маршруты через импорт `src.api.api` и возвращает `shared.app`.
3. **Продакшн-запуск *(изначально `Makefile::RUN_SERVER`, перенесено в `CMD` образа `prod` в `deployment/code_server.dockerfile` по [0027](0027-reproducible-env-db-bootstrap-and-healthcheck.md), с `--no-control-socket`)*:**
   - `gunicorn --workers 4 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - --timeout 30 "src.api.wsgi:create_app()"` (без `--preload`).
   - 4 sync-воркера снимают упор в GIL на CPU-ёмких запросах `POST /auth/login`; при дефолтном пуле SQLAlchemy (`pool_size=5`, `max_overflow=10`) максимум соединений составляет `4 × 15 = 60`, что укладывается в дефолтный лимит MySQL (`max_connections = 151`).
4. **E2E-тесты (`tests/conftest.py`):**
   - `sys.executable -m gunicorn --workers 1 --threads 8 --bind 127.0.0.1:5000 --error-logfile - --timeout 30 "src.api.wsgi:create_app(server_mode='test')"`.
   - 1 воркер с 8 потоками (`gthread`) быстро стартует перед каждым тестом, проверяет реальную WSGI-точку входа и обеспечивает настоящую параллельность для `tests/routes/test_concurrency.py` (`PARALLEL_REQUESTS = 8`, синхронизация через `GET_LOCK`/`SLEEP` в MySQL). Access-лог Gunicorn в тестах отключён, чтобы не дублировать записи `@log_request` в `server_api.log`.
5. **Локальная отладка (`start.py` / `src/api/api.py`):**
   - `start.py` сохранён для быстрой локальной отладки: напрямую вызывает `wsgi.create_app()` и `app.run(host="127.0.0.1", port=5000)`, а функция `run_server()` удалена из `src/api/api.py`, что позволило удалить временное исключение `"src/api/api.py" = ["S104"]` из `pyproject.toml`.

## Почему
Gunicorn даёт предсказуемый multi-process WSGI-рантайм в Linux-контейнерах с минимальной конфигурацией, снимает ограничение GIL на PBKDF2-логинах и унифицирует способ запуска между продакшном и e2e-тестами. Отказ от `--preload` гарантирует изоляцию пула SQLAlchemy в каждом воркере.

## Варианты

### Вариант A (выбран): Gunicorn + `create_app()` в `src/api/wsgi.py`, `start.py` на `127.0.0.1`
- Плюсы: стандартный WSGI-сервер на чистом Python; минимальный diff; сохраняется быстрая локальная отладка через `start.py`; e2e-тесты проверяют настоящую WSGI-точку входа.
- Минусы: в проекте остаются две точки запуска (`gunicorn` и dev `start.py`).

### Вариант B: Waitress (многопоточный WSGI-сервер)
- Плюсы: кроссплатформенный (работает на Windows).
- Минусы: однопроцессная модель на потоках не снимает упор в GIL при одновременных PBKDF2-логинах.
- Почему не выбран: не решает ключевую проблему GIL под CPU-нагрузкой `POST /auth/login`.

### Вариант C: uWSGI
- Плюсы: высокая гибкость и производительность.
- Минусы: требует компиляции C-расширения при сборке образа и сложнее в настройке.
- Почему не выбран: избыточная сложность для MVP-бэкенда.

## Последствия
- После добавления `gunicorn` требуется пересборка базового Docker-образа (`make build-os`).
- Контракт HTTP API и клиентская часть (`client/`) не меняются.

## Условия пересмотра
- Переход на асинхронный фреймворк (ASGI / Uvicorn) или необходимость настройки пула соединений под большее число воркеров при росте нагрузки.
