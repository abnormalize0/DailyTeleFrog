---
id: 0129
title: Исключить значения полей запросов из журналов ошибок
areas: [logging, api, tests]
date: 2026-12-15
priority: P1
audit: "0120"
findings: [AUD-008]
---

# 0129. Исключить значения полей запросов из журналов ошибок

## Цель

Сохранить диагностическую ценность журнала без повторного вывода пользовательских данных через тело ошибки.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P1 · AUD-008.

`src/db/user.py:164–168,433–450` включает email в detail при конфликте. `src/api/decorators.py:143–152` пишет тело ошибки. На тестовой регистрации ответ 409 оставил маркер email в логе вопреки ADR 0022.

## Инварианты

Чувствительные значения не попадают в журнал через отражённый текст ошибок. Клиент продолжает получать согласованный ответ.

## Первопричина

При конфликте значение поля подставляется в detail. Декоратор повторно выводит тело ошибки независимо от безопасной сводки входного запроса.

## Область изменений

`log_request`, `safe_api`, `problem_response`, `user.add_user`, `user.update_email`, тесты `test_logging.py`. Сверить штатные ответы и диагностический путь исключений с ADR 0022.

## Ограничения

Только синтетические маркеры. Не раскрывать реальные данные в отчётах. Не менять публичные тексты ради фильтрации логов.

## Контракт API

`POST /users` и `PUT /users/me/email` сохраняют статус 409 и Problem Details. Меняется только внутреннее журналирование.

## Критерии приёмки

- [x] AC-01 (AUD-008). При конфликте регистрации и смены email ни запрос, ни запись результата не содержат адреса или других чувствительных полей. Ответ клиенту сохраняется.
- [x] AC-02 (AUD-008). Журнал сохраняет HTTP-метод, статус и тип ошибки. Проверки паролей, токенов и больших тел проходят.

## Проверочные сценарии

- AC-01. Создать конфликт с уникальным тестовым адресом в обоих маршрутах. Сверить полный 409 через `assert_error` и искать маркер во всём логе запроса, включая строку Result.
- AC-02. Сопоставить лог успешного запроса и ошибок 4xx с исходными тестами. Проверить отсутствие секретов и сохранение диагностических полей. Для исключений не выдавать гипотезу за подтверждённую утечку.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0129-redact-error-response-logs`.
- **Что сделано** — добавлена `_summarize_error_response()` в `src/api/decorators.py`, которую вызывает `log_request` при `result.status_code >= 400`: вместо сырого тела ответа логируются только фиксированные метаданные Problem Details (`error_type` и `error_title` с обрезкой до 256 символов), а `detail`, `errors` и тела не-Problem-Details ответов исключены из журнала. Обновлены unit-тесты в `src/api/tests/test_decorators.py` и e2e-тесты в `tests/routes/test_logging.py` (по согласованию `ALLOW_TEST_CHANGES_PATHS`), оформлен ADR `decisions/0030-redact-error-response-logs.md` (`supersedes: 0022`) и обновлён `decisions/0022-sensible-request-logging.md` (`status: superseded`, `superseded_by: 0030`).
- **Причины и решения** — `user.add_user` и `user.update_email` включают email в `detail` ответа `409 Conflict`, а `log_request` ранее логировал всё тело ответа при `status >= 400`. Вместо хрупкого маскирования `detail` выбран структурный отказ от вывода `detail`/`errors`/сырого тела (как и для тела входящего запроса), при полном сохранении клиентского контракта API.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (AUD-008) | `src/api/tests/test_decorators.py::test_log_request_redacts_problem_detail_and_logs_error_type` (Red → Green) и e2e `tests/routes/test_logging.py::test_email_conflict_response_not_leaked_to_log` (`make test`, 141 passed): `assert_error` на 409 в `POST /users` и `PUT /users/me/email` с полным `detail`, маркер email и пароли отсутствуют во всём логе сервера | PASS |
| AC-02 (AUD-008) | `tests/routes/test_logging.py` (5/5 passed: большие тела, секреты/Authorization, 413, 422, 409) и `src/api/tests/test_decorators.py` (16/16 passed, включая не-Problem-Details 400 и битый Problem JSON): в логе сохраняются метод, путь, `actor`, статус, `error_type` и `error_title`; `safe_api` сохраняет штатный диагностический traceback | PASS |

**Проверенные аналогичные места** — все доменные ошибки (`user.add_user`, `user.update_email`, `request_status.not_found`, 422 валидация `src/api/validation.py`, 401/403 `auth.py`/`backend.py`) проходят через `problem_response` (`application/problem+json`) с фиксированными `type`/`title` из `ERROR_HTTP_MAP`; `handle_http_exception` отдаёт `about:blank` и `error.name`; ветка `RequestEntityTooLarge` в `log_request` логирует только `413 Request Entity Too Large` без тела; произвольные ответы `>= 400` не с `application/problem+json` и битый JSON отсекаются без вывода тела. Других точек логирования HTTP-ответов в `src/` нет.
