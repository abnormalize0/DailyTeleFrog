---
id: 0163
title: Усилить ассерты CORS preflight (Access-Control-Allow-Headers и assert_preflight_allows)
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-012]
---

# 0163. Усилить ассерты CORS preflight (`Access-Control-Allow-Headers` и `assert_preflight_allows`)

## Цель

Исключить пропуск регрессий CORS preflight (потери заголовка `Authorization` в `Access-Control-Allow-Headers`, неверного статуса, чужого `Origin` или непустого тела `OPTIONS`) в unit- и e2e-тестах CORS.

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-012`.

`tests/helpers.py:217-237` (`assert_preflight_allows`), `tests/routes/test_cors.py:25-39`, `src/api/tests/test_cors.py:113-129`. Все три проверки отправляют `Access-Control-Request-Headers: Authorization`, но **ни одна** не проверяет заголовок ответа `Access-Control-Allow-Headers`. Если в `src/api/shared.py:130` ограничить `allow_headers=["Content-Type"]`, все авторизованные кросс-доменные запросы браузера сломаются, а оба `test_cors.py` останутся зелёными. Кроме того, `assert_preflight_allows` проверяет только наличие метода в `Access-Control-Allow-Methods` без проверки `status_code in (200, 204)`, пустого тела `b""` и `Access-Control-Allow-Origin`.

## Инварианты

Каждый preflight-тест CORS (unit, e2e и `assert_preflight_allows`) проверяет точный статус (`200`/`204`), пустое тело (`b""`), точный `Access-Control-Allow-Origin`, разрешённый метод в `Access-Control-Allow-Methods` и разрешение `Authorization` (регистронезависимо) в `Access-Control-Allow-Headers` (`AGENTS.md` п. 6, ADR `0025`).

## Первопричина

В preflight-запросы добавили `Access-Control-Request-Headers: Authorization`, но забыли соответствующий ассерт на ответный заголовок и не синхронизировали старый хелпер `assert_preflight_allows` с ADR `0025`.

## Область изменений

- `tests/helpers.py` (`assert_preflight_allows`).
- `tests/routes/test_cors.py` (`test_cors_allowed_origin_receives_header` и проверка запрещённого origin на `OPTIONS`).
- `src/api/tests/test_cors.py` (`test_options_preflight_works_for_all_routes_without_custom_json`).

## Ограничения

- Правка существующих тестов и `tests/helpers.py` требует явного согласования `ALLOW_TEST_CHANGES_PATHS`.
- Код приложения (`src/api/shared.py`) менять не требуется, если текущая конфигурация уже проходит усиленные ассерты.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-012). `assert_preflight_allows`, `src/api/tests/test_cors.py` и `tests/routes/test_cors.py` проверяют `status_code in (200, 204)`, `content == b""`, точный `Access-Control-Allow-Origin`, метод в `Access-Control-Allow-Methods` и наличие `authorization` (или `*`) в `Access-Control-Allow-Headers`.
- [ ] AC-02 (AUD-20261221-0456784-012). При временном сужении `allow_headers=["Content-Type"]` в `src/api/shared.py::configure_cors` (Red-проверка) оба набора тестов CORS (`src/api/tests/test_cors.py` и `tests/routes/test_cors.py`) гарантированно падают.

## Проверочные сценарии

- AC-01. Проверить в `tests/routes/test_cors.py` и `src/api/tests/test_cors.py` разрешённый и запрещённый `Origin` (для запрещённого — отсутствие `Access-Control-Allow-Origin` и `Access-Control-Allow-Headers`).
- AC-02. Локальная мутация `allow_headers=["Content-Type"]` в `configure_cors` → падение unit и e2e тестов CORS → откат мутации → зелёный `make verify` и `make test`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.
