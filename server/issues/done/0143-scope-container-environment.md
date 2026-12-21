---
id: 0143
title: Ограничить набор переменных окружения каждого контейнера
areas: [deploy, infra]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-025]
---

# 0143. Ограничить набор переменных окружения каждого контейнера

## Цель

Разделить параметры MySQL, приложения, инициализации и тестов по назначению.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-025.

`Makefile:23,27,40,88–94` передаёт общий `.env`. Сервер получает параметры администратора MySQL, тестовое окружение получает рабочий URL. Внешняя утечка не установлена.

## Инварианты

Каждый контейнер получает только нужные его роли реквизиты. Тестовые операции остаются изолированными от рабочей БД.

## Первопричина

Одинаковый env-файл передаётся разным процессам без отбора переменных по назначению.

## Область изменений

`Makefile` — run, init-db, restart-server, test-env, test и test-unit. Проверить переменные Dockerfile, конфигурацию, `.env.example` и инструкции. ADR 0027. Зависимость — защита из 0121.

## Ограничения

Использовать синтетические значения и проверять имена без печати секретов. Не передавать рабочие реквизиты в тесты для проверки изоляции.

## Критерии приёмки

- [x] AC-01 (AUD-025). У приложения нет корневого пароля MySQL, у тестового окружения отсутствует рабочий URL. Каждой роли доступны необходимые ей параметры.
- [x] AC-02 (AUD-025). Запуск, init-db, health и тесты работают с разделённой конфигурацией. Защита из 0121 и инструкции соответствуют новой передаче параметров.

## Проверочные сценарии

- AC-01. На изолированном стенде сопоставить множества имён переменных контейнеров приложения, БД и тестов с их потребителями. Проверить отсутствие запрещённых имён.
- AC-02. Выполнить запуск с нуля, повторную инициализацию и тесты. Повторить отрицательный случай 0121 на одноразовых схемах без передачи реальных реквизитов.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0143-scope-container-environment`.
- **Что сделано:**
  - Добавлен скрипт `deployment/scoped_env.py` (только стандартная библиотека Python 3.12), который парсит `ENV_FILE`, отбирает переменные строго по белому списку роли (`db`, `init-db`, `server`, `db-test`, `server-test`), очищает управляемые переменные из окружения процесса `docker` и передаёт только разрешённые имена флагами `-e NAME` (без значений в `argv`/`ps` и без временных файлов на диске).
  - Обновлён `Makefile`: все 5 запусков контейнеров (`run` для `db`, `init-db`, `RUN_SERVER` для `run`/`restart-server`, `test-env` для `db-test` и `server-test`) переведены на `deployment/scoped_env.py` и единый `ENV_FILE`. В `db-test` вместо рабочего `MYSQL_ROOT_PASSWORD` передаётся `MYSQL_RANDOM_ROOT_PASSWORD=1`, а в `MYSQL_DATABASE` подставляется `MYSQL_TEST_DATABASE` (с fallback на `MYSQL_DATABASE`).
  - Исправлена утечка окружения в `src/tests/db_guard.py::create_guarded_test_engine`: замена `load_dotenv(..., override=False)` на `dotenv_values(...)` в локальный словарь `environ` без мутации `os.environ` (при локальном запуске вне Docker в `os.environ` записывается только проверенный `MVP_DB_URL_TEST`).
  - Синхронизированы `.env.example`, `deployment/code_mysql.dockerfile`, `deployment/code_server.dockerfile`, `README.md` и `docs/dev-commands.md`.
- **Причины и решения:**
  - Первопричина AUD-025: все цели `Makefile` передавали контейнерам общий `--env-file .env`, из-за чего `server` получал `MYSQL_ROOT_PASSWORD`, а `server-test` и `db-test` — рабочий `MVP_DB_URL_PRODUCTION` и `MYSQL_ROOT_PASSWORD`.
  - При проверке на изолированном стенде без `MVP_DB_URL_PRODUCTION` в `server-test` выявилась скрытая мутация `os.environ` через `load_dotenv` в `src/tests/db_guard.py`: тест `test_create_guarded_test_engine_loads_prod_url_from_dotenv` записывал `MVP_DB_URL_PRODUCTION` в глобальный `os.environ`, что ломало следующий тест `test_unit_db_engine_fixture_disposes_pool_on_teardown`. Переход на `dotenv_values` устранил утечку при сохранении локального поведения `pytest`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-025) | Изолированный стенд (`verify_0143.sh`, синтетический env-файл, проверка имён без печати секретов): `db` = `{MYSQL_DATABASE, MYSQL_PASSWORD, MYSQL_ROOT_PASSWORD, MYSQL_USER}`; `init-db` = `{MVP_DB_URL_PRODUCTION}`; `server` = `{CORS_ORIGINS, MVP_DB_URL_PRODUCTION}`; `db-test` = `{MYSQL_DATABASE (из MYSQL_TEST_DATABASE), MYSQL_PASSWORD, MYSQL_RANDOM_ROOT_PASSWORD, MYSQL_USER}`; `server-test` = `{MVP_DB_URL_TEST, MVP_PATH}`. Также `check_scoped_env.py` проверил все 5 ролей, отсутствие секретов в `argv`/ошибках, очистку хостовых переменных и негативные кейсы. | PASS |
| AC-02 (AUD-025) | `verify_0143.sh`: холодный `make run`, повторный идемпотентный `make init-db`, `GET /health` (`{"status":"ok"}`), `make restart-server`, `make test-env`, 46/46 `src/tests/test_db_guard.py` и негативная проверка 0121 на нетестовой схеме `dtf_0143_prod` без `MVP_DB_URL_PRODUCTION` (`RuntimeError` до DDL без раскрытия пароля). `ALLOW_PROTECTED_PATHS="Makefile" ALLOW_TEST_CHANGES_PATHS="src/tests/db_guard.py" make verify`: `GUARD PASSED`, 64 passed, `QUALITY GATE PASSED`. Полный `make test`: 722 unit + 155 e2e = 877 passed. | PASS |

**Проверенные аналогичные места:**
- Все запуски `docker run` в `Makefile` (`db`, `init-db`, `server` в `run`/`restart-server`, `db-test`, `server-test`) переведены на `SCOPED_DOCKER_RUN`; оставшихся `--env-file` в `Makefile` нет.
- Все потребители переменных (`src/config.py`, `src/db/init_db.py`, `src/api/wsgi.py`, `src/api/shared.py`, `tests/conftest.py`, `tests/helpers.py`, `deployment/code_mysql.dockerfile`) сверены с ролями; других вызовов `load_dotenv`/`dotenv_values` в репозитории нет.

**Оставшиеся ограничения:**
- Уже созданный до 0143 контейнер `db` сохранит старый набор переменных до пересоздания (`make stop && make run`).
