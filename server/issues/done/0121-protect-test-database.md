---
id: 0121
title: Защитить рабочую БД от пересоздания тестовыми фикстурами
areas: [db, tests, deploy]
date: 2026-12-15
priority: P0
audit: "0120"
findings: [AUD-001]
---

# 0121. Защитить рабочую БД от пересоздания тестовыми фикстурами

## Цель

Разделить локальные схемы и проверять цель до любого разрушительного DDL в обоих наборах тестов.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P0 · AUD-001.

`.env.example:13–16` предлагает заменить оба хоста на `127.0.0.1`. При одинаковых порте и схеме тесты попадают в рабочую БД. `src/conftest.py:40–43` и `tests/conftest.py:84–85,157–158` вызывают `drop_all` без проверки. Образец добавлен в #105.

## Инварианты

Рабочие таблицы и данные сохраняются при запуске любого слоя тестов, даже если локальная конфигурация ошибочна.

## Первопричина

Обе фикстуры доверяют URL тестового подключения и выполняют DDL без проверки цели. По инструкции для локального запуска оба адреса могут указывать на одну схему.

## Область изменений

Обе фикстуры `db_engine`, фикстура `server`, загрузка окружения, `.env.example`, README и `docs/dev-commands.md`. Сверить локальный режим, `make test` и `make test-unit` с ADR 0010 и 0027.

## Ограничения

Никаких опытов на рабочей схеме и вывода паролей. Сохранить изоляцию Docker. Защита должна работать и без передачи рабочих реквизитов тестовым контейнерам, как предусмотрено в 0143.

## Критерии приёмки

- [x] AC-01 (AUD-001). Для unit и e2e защита срабатывает до первого DDL при совпадении схемы и сервера, включая разные учётные записи.
- [x] AC-02 (AUD-001). Документированные локальные цели разделены. Обе штатные тестовые конфигурации позволяют пересоздать только тестовые таблицы.

## Проверочные сценарии

- AC-01. На одноразовом экземпляре поместить контрольную строку в условно рабочую схему. Поочерёдно направить обе фикстуры в неё под одинаковыми и разными пользователями. Проверить явный отказ до DDL и сохранность строки.
- AC-02. Дать фикстурам отдельную схему, проверить подготовку и повторный запуск. Повторить с `db` и `db-test` в раздельных сетях. Сверить пример подключения с командами запуска.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0121-protect-test-database`.
- **Что сделано:**
  - Добавлен общий модуль защиты `src/tests/db_guard.py` (`is_test_schema_name`, `validate_test_db_url`, `assert_safe_test_engine`, `create_guarded_test_engine`, `reset_test_schema`), автоматически исключаемый из прод-образа `code_server:1.0`.
  - Фикстуры `db_engine` и `commit_rows` в `src/conftest.py`, а также `db_engine` и `server` в `tests/conftest.py` переведены на `create_guarded_test_engine` и `reset_test_schema` (проверка цели и `SELECT DATABASE()` до любого `drop_all`/`create_all`, очистка `engine` при отказе, защита traceback через `__tracebackhide__` и `_fail_guard` без вывода паролей и `os.environ`).
  - Разделены схемы в `.env.example` (`MYSQL_DATABASE=dailytelefrog`, `MYSQL_TEST_DATABASE=dailytelefrog_test`, `MVP_DB_URL_TEST=.../dailytelefrog_test`), в `Makefile` (`test-env`) добавлено переопределение `MYSQL_DATABASE` значением `MYSQL_TEST_DATABASE` для `db-test` (с сохранением совместимости при отсутствии `MYSQL_TEST_DATABASE`), обновлены `README.md` и `docs/dev-commands.md`.
  - Добавлены unit- и e2e-тесты `src/tests/test_db_guard.py` и `tests/routes/test_db_guard_e2e.py`.
- **Причины и решения** — обе фикстуры выполняли `drop_all` без проверки цели, а `.env.example` использовал одинаковую схему `dailytelefrog` для `db` и `db-test`. Выбрана двойная fail-closed защита: (1) обязательный маркер тестовой схемы (`test`, `*_test`, `test_*`, `*-test`, `test-*`) в URL и `SELECT DATABASE()`, что работает и без передачи `MVP_DB_URL_PRODUCTION` (совместимость с 0143), и (2) сверка нормализованной цели `(canonical_host, port or 3306, schema.lower())` и `unix_socket` с `MVP_DB_URL_PRODUCTION` независимо от учётных данных, драйвера и алиасов loopback (`localhost`/`127.0.0.1`/`::1`/`0.0.0.0`); непарсящаяся `MVP_DB_URL_PRODUCTION` отклоняется fail-closed.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-001) | `src/tests/test_db_guard.py` (`test_unit_db_engine_refuses_when_test_matches_production`, `test_reset_test_schema_refuses_matching_prod_and_preserves_row`, `test_unit_db_engine_refuses_non_test_schema_without_production_url`, `test_validate_test_db_url_blocks_same_server_and_schema_variants`, `test_create_guarded_test_engine_loads_prod_url_from_dotenv`), `tests/routes/test_db_guard_e2e.py` (3 теста) и прогон на одноразовом MySQL (`verify_0121.sh`): 8 сценариев (unit и e2e, одинаковый и разный пользователь, с `MVP_DB_URL_PRODUCTION` и без неё в режиме 0143, схема `dailytelefrog_test` при совпадении с prod) — явный `RuntimeError` до DDL, контрольные строки сохранены, пароли отсутствуют в выводе (включая `pytest -l`). | PASS |
| AC-02 (AUD-001) | `.env.example`, `Makefile` (`MYSQL_TEST_DATABASE=dailytelefrog_test` для `db-test`), `README.md`, `docs/dev-commands.md`; `make test-unit` (671 passed), `make test` (671 unit + 130 e2e passed), `test_reset_test_schema_allows_repeated_runs_without_prod_url`, `test_validate_test_db_url_allows_separated_targets` и `verify_0121.sh`: начальный и повторный запуски на отдельной схеме `dailytelefrog_test` и в раздельных сетях `db` (`dailytelefrog`) / `db-test` (`dailytelefrog_test`) пересоздают только тестовые таблицы, контрольная строка в рабочей схеме сохранена. | PASS |

**Проверенные аналогичные места:**
- `src/conftest.py` (`db_engine`, `commit_rows`) и `tests/conftest.py` (`db_engine`, `server`) — все точки разрушительного DDL проходят через `create_guarded_test_engine` и `reset_test_schema`.
- `src/db/tests/test_init_db.py` (`drop_all` и `init_db.main(["--mode", "test"])`), `tests/conftest.py::fail_write` и `tests/routes/test_concurrency.py` — работают поверх уже проверенного `db_engine`.
- `src/db/init_db.py` (`make init-db`, `make run`) — выполняет только идемпотентный `create_all`; `src/api/wsgi.py` и `start.py` DDL не выполняют.
- `deployment/code_server.dockerfile` — проверено, что прод-образ `code_server:1.0` не содержит `/app/src/tests` и `/app/src/conftest.py`.

**Оставшиеся ограничения:**
- Тестовая схема (локально и в Docker) обязана иметь маркер `test` в имени (`test`, `*_test`, `test_*`, `*-test`, `test-*`), а если в окружении задана `MVP_DB_URL_PRODUCTION`, она должна быть синтаксически корректным URL со схемой.
