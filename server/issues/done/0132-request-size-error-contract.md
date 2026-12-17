---
id: 0132
title: Согласовать ошибки превышения лимита тела запроса
areas: [api, logging, tests]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-014]
---

# 0132. Согласовать ошибки превышения лимита тела запроса

## Цель

Согласовать приоритет 400 и 413 с ADR 0011 и 0022 и явно описать поведение для неверного Content-Type.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-014.

`src/api/decorators.py:67–74`, `src/api/validation.py:284–300`. При 20 МиБ + 1 байт JSON даёт 413, text/plain — 400. Обе ветки отклоняют запрос. Компромисс зафиксирован в `issues/REJECT_LOG.md` для #7.

## Инварианты

При одинаковом размере и типе тела клиент получает документированный результат. Неверный Content-Type не требует вычитывания заведомо большого потока.

## Первопричина

При неподдерживаемом типе `get_json(silent=True)` может завершиться без чтения. Ограничение Flask срабатывает на чтении, и первыми могут оказаться разные ошибки.

## Область изменений

`log_request`, `_summarize_body`, `parse_body`, `handle_http_exception`, `MAX_CONTENT_LENGTH`, контракты ошибок и `test_logging.py`. Сопоставить ADR 0011 и 0022.

## Ограничения

До изменения приоритета ошибок согласовать трактовку пересечения 400 и 413. Не увеличивать лимит и не выводить тело в лог.

## Контракт API

Для методов с телом определить приоритет 400 за ошибочный тип и 413 за размер. При изменении контракта обновить схемы, реестр и OpenAPI.

## Критерии приёмки

- [x] AC-01 (AUD-014). Для JSON и text/plain на границе и выше неё фактический код и Problem Details соответствуют согласованному правилу.
- [x] AC-02 (AUD-014). Документация, журналирование и при необходимости опубликованная схема отражают выбранную семантику. Заведомо избыточное тело не читается целиком ради журналирования.

## Проверочные сценарии

- AC-01. Подать синтаксически корректное JSON-тело и text/plain размером 20 МиБ и на байт больше. Сравнить статусы и содержимое ошибок, включая случай неверного типа под лимитом.
- AC-02. Повторить запросы с маркером в теле. Проверить запись результата без маркера и сравнить контракт клиента с ADR и тестами.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0132-request-size-error-contract`
- **Что сделано** —
  - В `src/api/decorators.py` (`_summarize_body`, `log_request`) и `src/api/validation.py` (`parse_body`) закреплён приоритет `413 > 400 > 422`: при `Content-Length > MAX_CONTENT_LENGTH` (20 МиБ) немедленно поднимается `RequestEntityTooLarge` (413 Problem Details через `handle_http_exception`) для любого `Content-Type` без чтения потока; для не-JSON запросов в пределах лимита (и `chunked` с не-JSON типом) `_summarize_body` не вызывает `request.get_data()`; добавлено логирование `Result: 413 Request Entity Too Large` при возникновении `RequestEntityTooLarge` внутри обработчика.
  - В `src/api/openapi.py` добавлен ответ `413` (`ProblemDetails`) для всех операций с `requestBody`, пересобран `server/openapi.json` (`make openapi`).
  - Синхронизированы ADR `decisions/0011-validation-422-and-pointer-detail.md` и `decisions/0030-redact-error-response-logs.md` (заменивший `0022`).
  - Добавлены unit-тесты в `src/api/tests/test_decorators.py`, `src/api/tests/test_openapi.py` и e2e-тест в `tests/routes/test_logging.py`.
- **Причины и решения** — ранее `request.get_json(silent=True)` при не-JSON `Content-Type` возвращал `None` без проверки `MAX_CONTENT_LENGTH`, а `_summarize_body` при `content_length is None` вызывал `request.get_data()`. По согласованию с пользователем выбран единый транспортный приоритет `413 > 400 > 422` по `Content-Length` (как в ADR `0030` и типовых reverse-proxy) с отражением `413` в `openapi.json`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/api/tests/test_decorators.py::test_oversized_text_plain_returns_413_without_reading_stream` (PASS), `tests/routes/test_logging.py::test_request_size_boundary_and_content_type_priority` в `make test` (PASS: `text/plain` 128 Б и 20 МиБ → `400 /errors/bad-request`, `text/plain` 20 МиБ + 1 → `413 about:blank`, JSON 20 МиБ → `422 /errors/validation`, JSON 20 МиБ + 1 → `413 about:blank`) | PASS |
| AC-02 | `src/api/tests/test_decorators.py::test_oversized_text_plain_returns_413_without_reading_stream`, `test_chunked_non_json_body_not_read_by_log_request`, `test_log_request_logs_413_raised_inside_handler` (PASS с `_ForbiddenReadStream`); `src/api/tests/test_openapi.py::test_openapi_documents_413_for_operations_with_request_body` и `test_openapi_spec_matches_committed_file` (PASS); `tests/routes/test_logging.py::test_request_size_boundary_and_content_type_priority` (PASS: маркеры тела отсутствуют в логе, статусы записаны); обновлены `decisions/0011` и `decisions/0030` | PASS |

**Проверенные аналогичные места** — проверены все пути чтения тела запроса: `parse_body` (`src/api/validation.py`), `_summarize_body` и `log_request` (`src/api/decorators.py`), `unexpected_body_errors` / `parse_query` / `require_no_params` (`src/api/text_rules.py`, маршруты `GET /articles`, `GET /health`, `PUT /articles/1/like`) — при `Content-Length > 20 МиБ` везде возвращается `413` без чтения потока; при `text/plain` ровно `20 МиБ` поток не читается и отдаётся `400`.
**Оставшиеся ограничения** — для `Transfer-Encoding: chunked` без заголовка `Content-Length` и `Content-Type: text/plain` поток не читается и отдаётся `400`; для `chunked` + `application/json` поведение ограничено Werkzeug (`LimitedStream` ограничивает чтение 20 МиБ без чтения сверх лимита).
