---
id: 0036
title: Перевести запуск сервера на WSGI-сервер Gunicorn
areas: [api, deploy, tests]
date: 2026-11-23
---

# 0036. Перевести запуск сервера на WSGI-сервер Gunicorn

## Проблема
В продакшне и e2e-тестах сервер запускается через встроенный dev-сервер Flask (`app.run()`), который не рассчитан на боевую нагрузку и упирается в GIL при параллельной обработке CPU-ёмких запросов.

## Как возникает и к чему приводит
- *Как возникает:* `Makefile` (`RUN_SERVER`) и `tests/conftest.py` запускают `start.py`, который вызывает `src/api/api.py::run_server()` → `shared.app.run(host="0.0.0.0", port=5000)` (dev-сервер Werkzeug).
- *Негативный эффект:*
  - dev-сервер Werkzeug не управляет воркерами, таймаутами и защитой от медленных соединений;
  - в `POST /auth/login` используется PBKDF2-HMAC-SHA256 на 600 000 итераций (~200–500 мс CPU на запрос), поэтому один процесс с потоками упирается в GIL при одновременных входах.

## Желаемое поведение
- Добавить `gunicorn` в зависимости и оформить запись в `decisions/` с обоснованием выбора и добавления новой внешней зависимости.
- Выделить WSGI-точку входа (например, фабрику `create_app()` в `src/api/wsgi.py` или `src/api/api.py`), настраивающую `db_url`, CORS и логирование без зависимости от CLI `start.py`.
- Перевести `Makefile` (`RUN_SERVER`) на запуск через `gunicorn` с несколькими воркерами (без `--preload`, чтобы не делить пул БД между процессами после `fork`) и выводом логов в `stdout`/`stderr`.
- Перевести `tests/conftest.py` на запуск тестового сервера через `gunicorn` с 1 воркером в тестовом режиме, чтобы e2e-тесты проверяли реальную WSGI-точку входа.
- После замены `app.run(host="0.0.0.0")` на Gunicorn удалить временное исключение `"src/api/api.py" = ["S104"]` из `pyproject.toml`.

## Готово, когда
- В `decisions/` зафиксировано решение о переходе на Gunicorn.
- `Makefile` (`RUN_SERVER`) и `tests/conftest.py` запускают сервер через `gunicorn`.
- Прогнан `black` и полный `make test` проходит.

## Итог
- **Ветка:** `issue-0036-gunicorn-wsgi-server`
- **Что сделано:**
  - Добавлен `gunicorn` в `deployment/requirements.txt` и оформлен ADR `decisions/0023-gunicorn-wsgi-server.md`.
  - Выделена WSGI-фабрика `src/api/wsgi.py::create_app(server_mode="production")` (инициализация `MVP_DB_URL_*`, перенастройка CORS через `shared.configure_cors`, настройка потокового логгера через `log.setup_api_logger`, регистрация маршрутов и `OPTIONS`); добавлены unit-тесты `src/api/tests/test_wsgi.py`.
  - Удалена `api.run_server()` из `src/api/api.py` и временное исключение `"src/api/api.py" = ["S104"]` из `pyproject.toml`; `start.py` оставлен для локальной отладки на `127.0.0.1:5000` поверх `wsgi.create_app()`.
  - `Makefile` (`RUN_SERVER`) переведён на `gunicorn --workers 4 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - --timeout 30 "src.api.wsgi:create_app()"` (без `--preload`).
  - `tests/conftest.py` переведён на `gunicorn --workers 1 --threads 8 --bind 127.0.0.1:5000 --error-logfile - --timeout 30 "src.api.wsgi:create_app(server_mode='test')"` с `start_new_session=True`, корректным завершением процесс-группы и ожиданием старта воркера при `ReadTimeout`.
  - Обновлены `docs/dev-commands.md` и `README.md`.
- **Причины и решения:**
  - В продакшне используется 4 sync-воркера без `--preload`, чтобы снять упор в GIL на PBKDF2-логинах и не делить пул SQLAlchemy между форкнутыми процессами.
  - В e2e-тестах выбран 1 воркер с 8 потоками (`gthread`): он быстро стартует перед каждым тестом и обеспечивает настоящую параллельность для `tests/routes/test_concurrency.py` (`PARALLEL_REQUESTS = 8` с `GET_LOCK`/`SLEEP` в MySQL).
  - В `_wait_for_server()` добавлена обработка `requests.Timeout`, так как master-процесс Gunicorn открывает listening socket до завершения импорта приложения воркером.
  - Для безопасной повторной настройки CORS в `create_app()` (в т.ч. после первого запроса в unit-тестах) `shared.configure_cors()` обновляет делегат единственного `app.after_request`-хука.
