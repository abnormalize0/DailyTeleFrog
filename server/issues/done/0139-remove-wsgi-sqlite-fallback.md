---
id: 0139
title: Устранить SQLite-фолбэк в тестах WSGI
areas: [tests, db]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-021]
---

# 0139. Устранить SQLite-фолбэк в тестах WSGI

## Цель

Использовать совместимую с MySQL конфигурацию при проверке фабрики приложения согласно ADR 0010.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-021.

`src/api/tests/test_wsgi.py:54,93` подставляет SQLite при отсутствии URL. С `connect_timeout` из #101 первое подключение даёт TypeError, но OPTIONS и OpenAPI обходятся без подключения.

## Инварианты

Тестовая фабрика использует совместимую конфигурацию MySQL. Отсутствие тестового адреса не приводит к неявному подключению другой БД.

## Первопричина

Ленивая инициализация маскирует несовместимость SQLite с параметром подключения MySQL. Проверки OPTIONS и OpenAPI не открывают соединение.

## Область изменений

`src/api/tests/test_wsgi.py`, `wsgi.create_app`, `shared.init_db`, `config.resolve_db_url` и фикстура восстановления состояния. ADR 0010 и 0023.

## Ограничения

Не подключаться к рабочей БД и не ослаблять `connect_timeout`. Учитывать изоляцию Engine из 0138.

## Критерии приёмки

- [x] AC-01 (AUD-021). Оба теста WSGI обходятся без запасного SQLite URL. Отсутствующий обязательный URL проверяется отдельным отрицательным тестом.
- [x] AC-02 (AUD-021). Повторный запуск фабрики сохраняет ожидаемые CORS, маршруты и состояние логгера, а после проверки восстанавливается окружение.

## Проверочные сценарии

- AC-01. На тестовой MySQL проверить открытие соединения. В отдельном сценарии убрать тестовый URL и проверить ошибку до подключения.
- AC-02. Дважды создать приложение, сверить число обработчиков, OPTIONS и OpenAPI с разрешённым и пустым CORS. Проверить состояние после завершения.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0139-remove-wsgi-sqlite-fallback`.
- **Что сделано** — в `src/api/tests/test_wsgi.py` удалён SQLite-фолбэк `os.getenv("MVP_DB_URL_TEST", "sqlite:///:memory:")` из обоих позитивных тестов (`test_create_app_test_mode_initializes_db_cors_and_logger` и `test_create_app_empty_cors_origins_is_fail_closed`), подключена фикстура `db_engine` (гарантирует безопасный MySQL URL `MVP_DB_URL_TEST` по 0121), добавлена проверка реального открытия соединения к тестовой MySQL (`SELECT 1` через `shared.get_session()` и `GET /health` → `200`), проверка неизменности `url_map`, числа `StreamHandler`, preflight `OPTIONS /users` с `Origin`/`Access-Control-Request-Method` и `/openapi.json` при двойном вызове `create_app("test")` с разрешённым и пустым CORS; фикстура `wsgi_module` переведена на контекстный менеджер `_isolated_wsgi_state()` с прямым сохранением/восстановлением `shared._cors_after_request` и `shared.cors`, добавлен тест `test_wsgi_fixture_restores_engine_cors_and_logger`.
- **Причины и решения** — `shared.init_db` передаёт `connect_timeout` для MySQL, что несовместимо с SQLite и маскировалось ленивым открытием соединения, так как `OPTIONS` и `/openapi.json` не обращаются к БД. Использование фикстуры `db_engine` (из `src/conftest.py`) гарантирует работу на настоящей тестовой MySQL согласно ADR 0010 и защиту от подключения к рабочей БД (0121) без ослабления `connect_timeout` и с сохранением изоляции Engine из 0138. Прямое сохранение `shared._cors_after_request` и `shared.cors` (как в `test_cors.py`) исключает рассинхрон с `os.environ["CORS_ORIGINS"]` при восстановлении.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/api/tests/test_wsgi.py::test_create_app_test_mode_initializes_db_cors_and_logger` и `test_create_app_empty_cors_origins_is_fail_closed` (без SQLite URL, с `db_engine`, реальный `SELECT 1` через `shared.get_session()` и `GET /health` → `200`), а также `test_create_app_missing_test_db_url_raises` (удаление `MVP_DB_URL_TEST` → `RuntimeError("MVP_DB_URL_TEST is not set")` до подключения, `shared._engine is None`) — все PASSED в полном `make test` (`722` unit + `150` e2e). | PASS |
| AC-02 | `src/api/tests/test_wsgi.py::test_create_app_test_mode_initializes_db_cors_and_logger`, `test_create_app_empty_cors_origins_is_fail_closed` (двойной `create_app("test")`, неизменность `url_map`, `len(stream_handlers) == 1`, `logger.level == DEBUG`, `OPTIONS /users` с `Origin` и `Access-Control-Request-Method`, `GET /openapi.json` при разрешённом и пустом CORS) и `test_wsgi_fixture_restores_engine_cors_and_logger` (восстановление `shared._engine`, CORS и логгера после выхода из `_isolated_wsgi_state()`) — все PASSED в полном `make test` (`722` unit + `150` e2e). | PASS |

**Проверенные аналогичные места** — поиск `sqlite` по `src/`, `tests/`, `quality/` и `Makefile` подтвердил отсутствие других SQLite-фолбэков (`src/tests/test_db_guard.py` проверяет отклонение `sqlite:///:memory:`, `src/tests/test_config.py` проверяет удаление legacy SQLite настроек, `src/conftest.py` содержит комментарий); аналогичные пути `resolve_db_url` / `create_app` (`src/api/wsgi.py`, `src/config.py`, `src/api/tests/test_deduplicated_helpers.py`, `src/db/tests/test_init_db.py`, `src/tests/test_start.py`) работают fail-fast без фолбэков; изоляция CORS приведена в соответствие с `src/api/tests/test_cors.py`.
