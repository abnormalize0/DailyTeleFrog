---
id: 0105
title: Очистить prod-образ от тестов и обновить Docker и зависимости (mysql 8.4, mysqlclient, .env.example)
areas: [deploy, infra]
date: 2026-12-11
---

# 0105. Очистить `prod`-образ от тестов и обновить Docker и зависимости (`mysql:8.4`, `mysqlclient`, `.env.example`)

## Задача
Убрать юнит-тесты и dev-скрипт из продакшн-образа `code_server:1.0` (сработало условие пересмотра `decisions/0010-unit-tests.md`), убрать ручное дублирование версий пакетов и актуализировать EOL/устаревшие зависимости Docker-окружения.

## Что известно
- `deployment/code_server.dockerfile` (строки 11, 13): `COPY src /app/src` копирует в `prod`-образ 33 файла юнит-тестов и `src/conftest.py` (импортирующий отсутствующие в `prod` `pytest`/`dotenv`), а также dev-скрипт `start.py`. В `decisions/0010-unit-tests.md` (строка 56) прямо указано условие пересмотра при разделении образов на `prod` и `test`.
- `deployment/code_mysql.dockerfile` (строка 2): зафиксирован `mysql:8.3.0` (Innovation-релиз, EOL в апреле 2024; актуальный LTS — `8.4`).
- `deployment/requirements.txt` (строка 6): `mysqlclient==2.1.1` (релиз 2022 года; официальная поддержка Python 3.12 добавлена с `2.2.0`).
- `deployment/requirements-dev.txt` (строки 12–19): вручную дублирует версии из `requirements.txt` и `requirements-test.txt` без `-r` и без проверки синхронности (при этом в `src/` также напрямую импортируются транзитивные `werkzeug` и `pydantic_core`).
- В `deployment/os_server.dockerfile` отсутствуют `PYTHONUNBUFFERED=1` / `PYTHONDONTWRITEBYTECODE=1`, а в Gunicorn (`code_server.dockerfile`) — `--worker-tmp-dir /dev/shm`.
- В репозитории нет шаблона `.env.example`, а в локальном `.env` присутствуют неиспользуемые `MYSQL_HOST`/`MYSQL_PORT` и отсутствует `CORS_ORIGINS`.
- `start.py:37-38` использует `os.mkdir(path)` вместо `os.makedirs(path, exist_ok=True)`.
- Правка `deployment/requirements-dev.txt` требует согласования `ALLOW_PROTECTED_PATHS`.

## Готово, когда
- Продакшн-образ `code_server:1.0` не содержит `src/**/tests/`, `src/conftest.py` и `start.py` (при сохранении их в stage `test`), обновлена пометка в `decisions/0010-unit-tests.md`.
- `code_mysql.dockerfile` обновлён на актуальный `mysql:8.4.x` LTS, `mysqlclient` обновлён до актуальной `2.2.x`, устранено ручное дублирование в `requirements-dev.txt` (через `-r requirements-test.txt` и синхронизацию версий), добавлены `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1` и `--worker-tmp-dir /dev/shm`.
- Добавлен шаблон `server/.env.example` со всеми актуальными переменными (`MVP_DB_URL_*`, `MVP_PATH`, `CORS_ORIGINS`, `MYSQL_*`), а в `start.py` `os.mkdir` заменён на `os.makedirs(..., exist_ok=True)`.
- `make build-os`, `make build-code`, `make build-db`, `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0105-update-docker-prod-contents-and-dependencies`
- **Что сделано:**
  - В `deployment/code_server.dockerfile` добавлен промежуточный stage `prod-src`, удаляющий `src/**/tests/` и `src/conftest.py` до копирования в `prod`; из `prod` убран `start.py` (в `test` всё сохранено); в `CMD` Gunicorn добавлен `--worker-tmp-dir /dev/shm`.
  - В `deployment/os_server.dockerfile` добавлены `PYTHONUNBUFFERED=1` и `PYTHONDONTWRITEBYTECODE=1`, а также копирование `deployment/requirements-base.txt`.
  - В `deployment/code_mysql.dockerfile` образ обновлён с `mysql:8.3.0` на LTS `mysql:8.4.13`.
  - Общие pure-Python рантайм-зависимости вынесены в `deployment/requirements-base.txt`; `requirements.txt` подключает `-r requirements-base.txt` и `mysqlclient==2.2.8`; `requirements-dev.txt` подключает `-r requirements-base.txt` и `-r requirements-test.txt` без ручного дублирования версий.
  - Создан шаблон `server/.env.example`, в `.gitignore` добавлено `!.env.example` (согласовано `ALLOW_PROTECTED_PATHS="deployment/requirements-dev.txt,.gitignore"`).
  - В `start.py` `os.mkdir` заменён на `os.makedirs(path, exist_ok=True)`, `main()` принимает опциональный `argv`; добавлены unit-тесты `src/tests/test_start.py` (включая негативный кейс с файлом вместо каталога).
  - Обновлены `decisions/0010-unit-tests.md` (закрыто условие пересмотра о разделении `prod`/`test`) и `README.md`.
- **Причины и решения:** промежуточный stage `prod-src` выбран вместо `RUN rm` внутри `prod`, чтобы тестовые файлы не оставались даже в промежуточных слоях `code_server:1.0` и без зависимости от BuildKit syntax-фронтенда. Выделение `requirements-base.txt` полностью устраняет дрейф версий между `requirements.txt` и `requirements-dev.txt`, сохраняя `make setup-dev` без системной зависимости `libmysqlclient-dev`. При следующем аудите (`make audit-prep`) стоит учесть `MINOR`-замечание из `issues/REJECT_LOG.md` по обработке директив `-r` в `quality/audit_prep.py`.
