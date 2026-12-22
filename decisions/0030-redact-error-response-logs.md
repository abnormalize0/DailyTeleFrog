---
id: 0030
title: Компактное логирование HTTP-запросов без вывода detail/errors ответов и лимит MAX_CONTENT_LENGTH
status: accepted
implementation: done
scope: [backend]
areas: [api, logging]
files: [server/src/api/decorators.py, server/src/api/shared.py, server/src/api/validation.py, server/src/api/openapi.py, server/openapi.json, server/src/api/tests/test_decorators.py, server/src/api/tests/test_openapi.py, server/tests/routes/test_logging.py]
date: 2026-12-16
updated: 2026-12-22
superseded_by:
supersedes: 0022
---

# 0030. Компактное логирование HTTP-запросов без вывода detail/errors ответов и лимит MAX_CONTENT_LENGTH

## Правило для агента
В `log_request` логируй только метаданные HTTP-запроса (метод, путь, имя обработчика, актора из `flask.g.actor` или `anonymous`, размер тела в байтах и список верхнеуровневых ключей JSON без значений, query-строку с обрезкой до 512 символов, статус ответа, заголовок `Location`) и при `status >= 400` только фиксированные метаданные Problem Details (`type` и `title` с обрезкой до 256 символов). Не пиши в лог значения полей тела, сырые заголовки запроса, поля `detail`/`errors` ответов с ошибками и сырое тело не-Problem-Details ответов; не вычитывай не-JSON поток ради логирования. В `shared.app` держи жёсткий лимит `MAX_CONTENT_LENGTH` (актуальное значение — `2 * 1024 * 1024`, 2 МиБ, см. [0032](0032-content-limits-blocks-and-server-preview.md)) с приоритетом `413 > 400 > 422` по заголовку `Content-Length` для любого `Content-Type`, отдавая `413` через общий `handle_http_exception` (`application/problem+json`) и отражая `413` в `openapi.json` для операций с `requestBody`.

## Контекст
Решение [0022](0022-sensible-request-logging.md) убрало дамп тела и заголовков входящего запроса, но оставило вывод полного тела ответа при `status >= 400`. На аудите [0120](../server/issues/done/0120-full-audit-v1-2026-12-14.md) (`AUD-008`) это привело к утечке email в журнал на ответах `409 Conflict` (`POST /users`, `PUT /users/me/email`), так как `detail` ответа клиенту содержит текст вида `User with email <email> already exists`. Менять публичные тексты ошибок ради фильтрации логов недопустимо.

## Решение
1. **Единая точка логирования операций:** сохраняется логирование на уровне декоратора `log_request` в `server/src/api/decorators.py` (вместе с `@log.timer` и `@safe_api`), без дублирующих доменных логов в `src/backend.py` и `src/db/`.
2. **Входящий запрос и `MAX_CONTENT_LENGTH`:** без изменений относительно [0022](0022-sensible-request-logging.md) — метод, путь, имя обработчика, `actor`, `body_bytes` и верхнеуровневые ключи JSON без значений, обрезанная до 512 символов query-строка, без заголовков, лимит `MAX_CONTENT_LENGTH` в `server/src/api/shared.py` (актуальное значение — `2 * 1024 * 1024`, 2 МиБ, см. [0032](0032-content-limits-blocks-and-server-preview.md)). Уточнение по пересечению с [0011](0011-validation-422-and-pointer-detail.md) (`413 > 400 > 422`):
   - при `Content-Length > MAX_CONTENT_LENGTH` запрос немедленно отклоняется с `413` (`RequestEntityTooLarge` → `handle_http_exception`) для любого `Content-Type` без вычитывания потока;
   - для не-JSON `Content-Type` в пределах лимита (а также при `Transfer-Encoding: chunked` без `Content-Length`) `_summarize_body` не вызывает `request.get_data()` ради логирования, и методы с `parse_body` возвращают `400 /errors/bad-request`;
   - если `RequestEntityTooLarge` возникает внутри обработчика (например, на chunked-запросе), `log_request` всё равно логирует `Result: 413 Request Entity Too Large` и пробрасывает исключение;
   - все операции с `requestBody` документируют ответ `413` (`ProblemDetails`) в `server/openapi.json`.
3. **Результат ответа при `status_code >= 400`:** вместо сырого тела ответа `log_request` вызывает `_summarize_error_response(result)`:
   - если `result.mimetype == "application/problem+json"` и тело является корректным JSON-объектом, извлекаются только непустые строковые поля `type` и `title` (с обрезкой до `_MAX_ERROR_META_LOG_LENGTH = 256`), формируя фрагмент `error_type=<type> error_title='<title>'`;
   - поля `detail`, `errors` и любые другие поля тела ответа в лог не пишутся;
   - если ответ не является корректным `application/problem+json` (например, plain text, битый JSON или произвольный JSON-словарь), логируется только статус ответа без тела.
4. **Диагностический путь исключений (`safe_api`):** при необработанном исключении `safe_api` по-прежнему пишет traceback в `logger.error` и отдаёт `500 /errors/internal-error`.

## Почему
- Отказ от логирования `detail`, `errors` и сырого тела ошибок следует тому же принципу, что и отказ от логирования значений тела запроса: утечка отражённых пользовательских данных (`email`, `username`, произвольных ключей в ошибках валидации) исключается структурно, а не хрупкими списками маскирования.
- При этом сохраняется диагностическая ценность журнала: по каждой ошибке видны HTTP-метод, путь, `actor`, HTTP-статус, `error_type` и `error_title`.
- Публичный контракт API (`409 Conflict` с `detail`, `422` с `errors`) остаётся неизменным.

## Варианты

### Вариант A (выбран): логировать только `type` и `title` из Problem Details
- Плюсы: минимальный код; структурная защита от утечки любых отражённых полей запроса; не зависит от конкретных формулировок `detail`.
- Минусы: в логе нет свободного текста `detail` и массива `errors`.

### Вариант B: оставить вывод `detail` и маскировать email/секреты регулярными выражениями
- Плюсы: в логе остаётся текст `detail`.
- Минусы: хрупкая эвристика, риск утечки других отражённых полей и новых сообщений об ошибках.
- Почему не выбран: противоречит базовому принципу компактного логирования без списков маскирования.

## Последствия
- `log_request` в `server/src/api/decorators.py` больше не пишет сырое тело ответа при `status >= 400`.
- Unit-тесты в `server/src/api/tests/test_decorators.py` и e2e-тесты в `server/tests/routes/test_logging.py` проверяют отсутствие `detail`/сырого тела в логе и наличие `error_type`/`error_title`.
- Клиентский контракт API не меняется.

## Условия пересмотра
- Переход на структурированное JSON-логирование с корреляционным `request_id` при выводе в продакшн.
- Появление загрузки медиафайлов напрямую через API (пересмотр `MAX_CONTENT_LENGTH`).
