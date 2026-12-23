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

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-012`.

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

- [x] AC-01 (AUD-20261221-0456784-012). `assert_preflight_allows`, `src/api/tests/test_cors.py` и `tests/routes/test_cors.py` проверяют `status_code in (200, 204)`, `content == b""`, точный `Access-Control-Allow-Origin`, метод в `Access-Control-Allow-Methods` и наличие `authorization` (или `*`) в `Access-Control-Allow-Headers`.
- [x] AC-02 (AUD-20261221-0456784-012). При временном сужении `allow_headers=["Content-Type"]` в `src/api/shared.py::configure_cors` (Red-проверка) оба набора тестов CORS (`src/api/tests/test_cors.py` и `tests/routes/test_cors.py`) гарантированно падают.

## Проверочные сценарии

- AC-01. Проверить в `tests/routes/test_cors.py` и `src/api/tests/test_cors.py` разрешённый и запрещённый `Origin` (для запрещённого — отсутствие `Access-Control-Allow-Origin` и `Access-Control-Allow-Headers`).
- AC-02. Локальная мутация `allow_headers=["Content-Type"]` в `configure_cors` → падение unit и e2e тестов CORS → откат мутации → зелёный `make verify` и `make test`.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.

## Итог

- **Ветка** — `issue-0163-strengthen-cors-preflight-assertions`.
- **Что сделано** — по явному согласованию `ALLOW_TEST_CHANGES_PATHS="tests/helpers.py,tests/routes/test_cors.py,src/api/tests/test_cors.py"` усилены ассерты CORS preflight:
  - `tests/helpers.py` (`assert_preflight_allows`): проверяются `status_code in (200, 204)`, пустое тело `b""`, точный `Access-Control-Allow-Origin` (добавлен опциональный `origin: str = "http://client.test"`), точное вхождение метода в разобранное множество `Access-Control-Allow-Methods` и наличие `authorization` (или `*`) в нижнерегистровом множестве `Access-Control-Allow-Headers`.
  - `tests/routes/test_cors.py`: `test_cors_allowed_origin_receives_header` переведён на `assert_preflight_allows("/users/me", "PATCH", origin=ALLOWED_ORIGIN)`; в `test_cors_disallowed_origin_receives_no_header` для `OPTIONS` добавлены проверки `status_code in (200, 204)`, `content == b""` и отсутствия `Access-Control-Allow-Origin`, `Access-Control-Allow-Headers`, `Access-Control-Allow-Methods`.
  - `src/api/tests/test_cors.py`: в `test_options_preflight_works_for_all_routes_without_custom_json` добавлена проверка точного метода в `Access-Control-Allow-Methods` и `authorization`/`*` в `Access-Control-Allow-Headers`; в `test_default_app_cors_is_fail_closed` усилена проверка `OPTIONS` (статус, пустое тело, отсутствие `ACAO`/`ACAH`/`ACAM`); добавлен `test_options_preflight_disallowed_origin_receives_no_cors_headers` для запрещённых `http://evil.test` и `http://clientXtest` при настроенном `CORS_ORIGINS`.
- **Причины и решения** — ранее preflight-тесты отправляли `Access-Control-Request-Headers: Authorization`, не проверяя ответный `Access-Control-Allow-Headers`, а `assert_preflight_allows` проверял только подстроку метода в `Access-Control-Allow-Methods`. Токенизация списков заголовков и методов через `split(",")` + `strip()` исключает ложноположительные совпадения по подстроке (`X-Authorization`, `INPUT`). Код `src/api/shared.py` не менялся: текущая конфигурация `flask-cors` уже удовлетворяет полному контракту на всех 24 маршрутах.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (`AUD-20261221-0456784-012`) | `tests/helpers.py::assert_preflight_allows`, `tests/routes/test_cors.py`, `src/api/tests/test_cors.py` проверяют статус `200/204`, `b""`, точный `ACAO`, точный метод в `ACAM`, `authorization`/`*` в `ACAH` и отсутствие CORS-заголовков для запрещённого `Origin`; `ALLOW_TEST_CHANGES_PATHS="tests/helpers.py,tests/routes/test_cors.py,src/api/tests/test_cors.py" make verify` (`GUARD PASSED`, `87 passed`, `QUALITY GATE PASSED`), `make test` (`900 passed` unit + `157 passed` e2e = `1057 passed`), независимый ревьюер — `APPROVE`. | PASS |
| AC-02 (`AUD-20261221-0456784-012`) | Временная мутация `allow_headers=["Content-Type"]` в `src/api/shared.py::configure_cors`: `.venv/bin/python -m pytest src/api/tests/test_cors.py -v --tb=short` → `FAILED test_options_preflight_works_for_all_routes_without_custom_json` (`assert ('authorization' in set() or '*' in set())`); в Docker `docker exec -w /app server-test python3 -m pytest tests/routes/test_cors.py -v --tb=short` → `FAILED test_cors_allowed_origin_receives_header` (`tests/helpers.py:262: assert "authorization" in allowed_headers or "*" in allowed_headers`). После отката мутации `make verify` и `make test` зелёные. | PASS |

**Проверенные аналогичные места**
- 13 остальных e2e-файлов в `tests/routes/` (`test_articles_item.py`, `test_articles_like.py`, `test_articles_dislike.py`, `test_comments_item.py`, `test_comments_like.py`, `test_comments_dislike.py`, `test_tags_subscription.py`, `test_tags_blacklist.py`, `test_users_me.py`, `test_users_me_email.py`, `test_users_me_password.py`, `test_users_subscription.py`, `test_users_blacklist.py`) — вызывают `assert_preflight_allows` и автоматически получили усиленный контракт без изменения их кода.
- `src/api/tests/test_wsgi.py:106-127, 170-178` — проверяет проброс `CORS_ORIGINS` в `create_app()` через `OPTIONS /users` без `Access-Control-Request-Headers`; вне области `0163` и `ALLOW_TEST_CHANGES_PATHS`.
- `tests/conftest.py:119` — readiness-проба `requests.options(LOCALHOST + "/users", timeout=1)` при запуске тестового сервера, не тест CORS-контракта.
