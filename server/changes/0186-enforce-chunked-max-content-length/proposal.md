---
id: 0186
title: Закрыть обход лимита 2 МиБ (413) при Transfer-Encoding chunked
areas: [api, security, logging, tests]
date: 2026-12-28
priority: P1
spec_required: false
recommended_model: sonnet
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-001]
---

# 0186. Закрыть обход лимита 2 МиБ (413) при `Transfer-Encoding: chunked`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-001`, `P1`, `E1`, `A03.2` / `A11.1`).

## Цель

Гарантировать отклонение любых HTTP-запросов с `Transfer-Encoding: chunked` и телом свыше `MAX_CONTENT_LENGTH` (`2 097 152` байт / `2 МиБ`) кодом `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`) с записью `Result: 413 Request Entity Too Large` в лог, исключив молчаливое усечение потока и ложный `201 Created` (`REQ-SYS-004`).

## Контекст и проблема

Каноническая спецификация `REQ-SYS-004` ([specs/system.md](../../specs/system.md#L69-L73)) требует, чтобы запрос на любой маршрут с `Content-Length > 2097152` **либо chunked-телом свыше `2 МиБ`** отклонялся с `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`).

На `HEAD dffae52` при воспроизведении против реального Gunicorn `27.0.1` (`werkzeug==3.1.9`) обнаружено:
1. `POST /articles` (`Content-Type: application/json`, `Transfer-Encoding: chunked`) с валидным JSON статьи + хвостовые пробелы до `2 097 252` байт (`2 МиБ + 100 Б`) вернул **`201 Created`** и сохранил статью в MySQL.
2. `POST /articles` (`Content-Type: application/json`, `Transfer-Encoding: chunked`) с JSON-строкой `2 097 264` байт вернул **`400 Bad Request`** вместо `413`.
3. `GET /health` с chunked-телом `> 2 МиБ` вернул **`422 Unprocessable Entity`** вместо `413`.

## Инварианты

- Приоритет `413 > 400 > 422` для запросов с `Content-Length > 2 097 152` сохраняется без вычитывания потока (`_ForbiddenReadStream`).
- Потребление памяти на chunked-запросе остаётся ограниченным `MAX_CONTENT_LENGTH` (`<= 2 МиБ + 1` байт).
- Логирование `log_request` по-прежнему не записывает значения тела, заголовки, `detail`/`errors`, и при `413` фиксирует `Result: 413 Request Entity Too Large` ([decisions/0030](../../decisions/0030-redact-error-response-logs.md)).
- Все 39 маршрутов (`parse_body`, `parse_query`, `require_no_params` / `unexpected_body_errors`) ведут себя единообразно.

## Первопричина

В `werkzeug 3.1.9` метод `LimitedStream.readall()` завершает чтение ровно на `_pos == limit` и не выполняет контрольное чтение `read(1)`, которое вызвало бы `on_exhausted()` → `RequestEntityTooLarge()`. Одновременно `enforce_max_content_length()` ([app/api/errors.py](../../app/api/errors.py#L86-L104)) проверяет только заголовок `Content-Length`.

В тестах (`app/api/tests/test_decorators.py:187-198`) `413` на chunked имитировался искусственным `raise RequestEntityTooLarge()`, а e2e-тесты `tests/spec/routes/test_logging.py` проверяли только `Content-Length`.

## Область изменений

- Целевая спецификация и ADR: `server/specs/system.md` (`REQ-SYS-004`), `decisions/0030-redact-error-response-logs.md` (синхронизировать уточнение по не-JSON chunked при необходимости).
- Код: `app/api/errors.py` (`enforce_max_content_length` / хелпер ограниченного чтения потока), `app/api/decorators.py` (`_summarize_body`), `app/api/validation.py` (`parse_body`), `app/api/text_rules.py` (`unexpected_body_errors`).
- Тесты: `app/api/tests/test_decorators.py` (замена/дополнение искусственного `raise` реальным `BytesIO` + `wsgi.input_terminated=True`), `tests/spec/routes/test_logging.py` (добавление новых e2e-кейсов chunked > 2 МиБ; при правке существующих строк — только через `make approve-test-change`).

## Ограничения

- Не ломать существующее поведение для `Content-Length <= 2 097 152` и `Content-Length > 2 097 152` без чтения потока.
- Для `Transfer-Encoding: chunked` с `Content-Type: text/plain` (не-JSON) согласовать, требуется ли считывать до `2 МиБ + 1` для `413` (строго по `REQ-SYS-004`) или отдавать `400` без вычитывания потока (по `decisions/0030:27`) — оба документа должны быть приведены к одному непротиворечивому правилу.
- Влияние на `client/`: `none` (приведение реализации к задокументированному `REQ-SYS-004`).

## Критерии приёмки

- [ ] AC-01. `POST /articles` с `Transfer-Encoding: chunked`, `Content-Type: application/json` и телом `2 097 153` байт (как валидный JSON + хвостовые пробелы, так и длинная JSON-строка) возвращает `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`), не создаёт запись в БД и логирует `Result: 413 Request Entity Too Large`.
- [ ] AC-02. `GET /health` (и аналогичные маршруты без тела, использующие `require_no_params` / `parse_query`) при chunked-теле `> 2 097 152` байт отклоняется с `413` (а не `422`), а валидный chunked JSON ровно `2 097 152` байт принимается штатно.
- [ ] AC-03. При `Content-Length > 2 097 152` поток по-прежнему не вычитывается (`_ForbiddenReadStream`), а `REQ-SYS-004` и `decisions/0030` полностью согласованы по поведению не-JSON chunked-запросов.
- [ ] AC-04. Unit-тесты в `app/api/tests/test_decorators.py` проверяют реальный поток `BytesIO` с `wsgi.input_terminated=True` (без ручного `raise RequestEntityTooLarge()`), а e2e-тест в `tests/spec/routes/test_logging.py` воспроизводит реальный HTTP/1.1 `Transfer-Encoding: chunked`.

## Проверочные сценарии

- AC-01 (TDD Red → Green). Авторизованный пользователь шлёт `POST /articles` (`Transfer-Encoding: chunked`, `Content-Type: application/json`, валидный JSON + пробелы до `2 097 153` байт) → до фикса `201`, после фикса `413 about:blank`, статей в БД `0`, в логе `Result: 413 Request Entity Too Large`.
- AC-02. Chunked `POST /articles` ровно `2 097 152` байт → `201`; `GET /health` с chunked `2 097 153` байт → `413 about:blank`.
- AC-03. `Content-Length: 2097153` + `_ForbiddenReadStream` → `413` без чтения потока; поведение `text/plain` chunked `> 2 МиБ` совпадает в коде, тесте, `REQ-SYS-004` и `decisions/0030`.

## Перед закрытием

1. Выполнить `black`, `make verify` и полный `make test`.
2. Пройти независимое ревью (`dailytelefrog-self-review` + `make check-review`).
3. Синхронизировать `specs/system.md` / `decisions/0030` (при уточнении не-JSON chunked).
4. Удалить `server/changes/0186-enforce-chunked-max-content-length/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и проверенные аналоги и предложить сообщение коммита `#186 ...`.
