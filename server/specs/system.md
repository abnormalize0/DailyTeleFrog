# Домен `system`: инфраструктура API, контракты ошибок, валидация и транзакционные инварианты

Каноническая спецификация системного слоя бэкенда DailyTeleFrog (`as-is`).
Машиночитаемые схемы запросов и ответов находятся в [server/openapi.json](../openapi.json); архитектурные обоснования — в [decisions/0004-rest-api.md](../decisions/0004-rest-api.md), [0007](../decisions/0007-input-rules.md), [0009](../decisions/0009-api-atomicity.md), [0011](../decisions/0011-validation-422-and-pointer-detail.md), [0025](../decisions/0025-native-pydantic-and-drop-options-schema.md), [0027](../decisions/0027-reproducible-env-db-bootstrap-and-healthcheck.md), [0030](../decisions/0030-redact-error-response-logs.md), [0031](../decisions/0031-list-item-json-pointer-index.md), [0032](../decisions/0032-content-limits-blocks-and-server-preview.md), [0034](../decisions/0034-nickname-uniqueness-and-cooldown.md) и [ARCH_INVARIANTS.md](../ARCH_INVARIANTS.md).

## Покрытие HTTP-операций (`meta`)

| Метод и путь | `operationId` | Авторизация | Требования (`REQ-ID`) |
|---|---|---|---|
| `GET /health` | `health_get` | `none` | `REQ-SYS-001`, `REQ-SYS-003`, `REQ-SYS-005`, `REQ-SYS-007` |
| `GET /openapi.json` | `openapi_get` | `none` | `REQ-SYS-002`, `REQ-SYS-003`, `REQ-SYS-005`, `REQ-SYS-007` |

## Роли доступа

Системные служебные маршруты (`GET /health`, `GET /openapi.json`) не используют авторизацию и ведут себя одинаково для гостя и залогиненного пользователя. Нереализованные роли из `not-started` ADR (`0013` платный подписчик, `0015` соавтор, `0017` роли сообществ) — **не реализовано** и не влияют на системный слой.

---

## Требования

### REQ-SYS-001. Проверка готовности сервиса и MySQL (`GET /health`)

- **GIVEN** сервер запущен и соединение с MySQL доступно (таймаут TCP-подключения к БД — `5` с)
- **WHEN** клиент отправляет `GET /health` без query-параметров и тела
- **THEN** сервер выполняет лёгкий запрос `SELECT 1` в MySQL без изменения данных
- **AND** возвращает `200 OK` (`application/json`) с телом `{"status": "ok"}`

- **GIVEN** MySQL недоступна или возвращает ошибку подключения/запроса
- **WHEN** клиент отправляет `GET /health`
- **THEN** сервер возвращает `503 Service Unavailable` (`application/problem+json`) с `type: "/errors/service-unavailable"`, `title: "Service unavailable"` и `detail: "Database is unavailable"`

- **GIVEN** клиент передаёт любой query-параметр или непустое тело в `GET /health`
- **WHEN** сервер обрабатывает запрос
- **THEN** сервер возвращает `422 Unprocessable Entity` с `type: "/errors/validation"` и непустым массивом `errors`

### REQ-SYS-002. Отдача детерминированной спецификации OpenAPI 3.1 (`GET /openapi.json`)

- **GIVEN** сервер запущен со всеми зарегистрированными маршрутами REST API
- **WHEN** клиент отправляет `GET /openapi.json` без query-параметров и тела
- **THEN** сервер возвращает `200 OK` (`application/json`) со спецификацией OpenAPI `3.1.0`, побайтово идентичной зафиксированному файлу `server/openapi.json` (включая все 37 операций, `components/schemas` без неиспользуемых схем и `securitySchemes.BearerAuth`)
- **AND** при наличии лишних query-параметров или тела возвращает `422 /errors/validation`

### REQ-SYS-003. Единый формат ошибок RFC 9457 Problem Details (`application/problem+json`)

**Scenario Outline:** сопоставление видов ошибок API и HTTP-ошибок маршрутизации в ответ Problem Details
- **GIVEN** при обработке запроса возникает ошибка класса `<error_class>`
- **WHEN** формируется HTTP-ответ
- **THEN** `Content-Type` равен `application/problem+json`, JSON сериализуется строго по RFC 8259 (без `NaN`/`Infinity`), статус равен `<http_status>`, а тело содержит `type: "<problem_type>"`, `title: "<title>"`, `status: <http_status>`, `detail` (непустая строка) и наличие поля `errors`: `<has_errors>`

**Examples:**

| error_class | http_status | problem_type | title | has_errors |
|---|---|---|---|---|
| синтаксически некорректное тело / неверный `Content-Type` | 400 | `/errors/bad-request` | `Bad request` | нет |
| отсутствующий, невалидный или истёкший токен | 401 | `/errors/invalid-token` | `Missing or invalid token` | нет |
| неверный логин или пароль при входе | 401 | `/errors/invalid-credentials` | `Invalid credentials` | нет |
| запрещённое действие или неверный текущий пароль | 403 | `/errors/forbidden` | `Forbidden` | нет |
| сущность из URL не найдена или скрыта удалением | 404 | `/errors/not-found` | `Resource not found` | нет |
| конфликт уникальности (`username` / `email` / `nickname`) | 409 | `/errors/conflict` | `Resource conflict` | нет |
| семантическая ошибка валидации параметров/значений | 422 | `/errors/validation` | `Invalid request parameters` | да (непустой `[{"pointer", "detail"}]`) |
| превышение доменного лимита частоты (опциональный заголовок `Retry-After` с целым `>= 1`, обязателен для `REQ-USR-012`) | 429 | `/errors/too-many-requests` | `Too many requests` | нет |
| недоступность БД на `GET /health` | 503 | `/errors/service-unavailable` | `Service unavailable` | нет |
| необработанное внутреннее исключение | 500 | `/errors/internal-error` | `Internal server error` | нет |
| HTTP-ошибка уровня маршрутизации/транспорта (`404`, `405`, `413` и др.) | код HTTP-ошибки | `about:blank` | стандартное имя статуса | нет |

- **AND** при необработанном не-HTTP исключении сервер записывает traceback в лог и отдаёт `500 /errors/internal-error` с `detail: "Unexpected error"`, а стандартные HTTP-ошибки (`404`, `405`, `413`) не превращаются в `500`
- **AND** ответ `405 Method Not Allowed` содержит заголовок `Allow` со списком разрешённых HTTP-методов маршрута

### REQ-SYS-004. Лимит размера запроса (`2 МиБ`) и приоритет `413 > 400 > 422`

- **GIVEN** на сервере действует глобальный лимит размера входящего HTTP-запроса `2 097 152` байт (`2 МиБ`, [0032](../decisions/0032-content-limits-blocks-and-server-preview.md))
- **WHEN** поступает запрос на любой маршрут с `Content-Length > 2097152` (при любом `Content-Type`, включая `text/plain` и `application/json`), либо с `Transfer-Encoding: chunked` и телом свыше `2 МиБ` (`Content-Type: application/json` на любом маршруте, а также любой `Content-Type` на маршрутах без тела)
- **THEN** запрос отклоняется с `413 Request Entity Too Large` (`application/problem+json`, `type: "about:blank"`) без вычитывания потока при наличии `Content-Length` (и с ограничением чтения до `2 МиБ + 1` байт при `Transfer-Encoding: chunked`)
- **AND** для `Transfer-Encoding: chunked` с не-JSON `Content-Type` (например, `text/plain` или без заголовка) на маршрутах с JSON-телом поток не вычитывается и сразу возвращается `400 /errors/bad-request` (см. [0030](../decisions/0030-redact-error-response-logs.md))
- **AND** в `server/openapi.json` код `413` отражён на всех операциях с `requestBody` (см. [0030](../decisions/0030-redact-error-response-logs.md))

**Scenario Outline:** приоритет ошибок при разборе тела в операциях с JSON-телом
- **GIVEN** операция принимает JSON-тело запроса
- **WHEN** клиент отправляет запрос `<case>`
- **THEN** сервер возвращает HTTP `<status>` и `type: "<problem_type>"`

**Examples:**

| case | status | problem_type |
|---|---|---|
| `Content-Length = 2097153`, `Content-Type: text/plain` или `application/json` | 413 | `about:blank` |
| `Transfer-Encoding: chunked`, тело `2097153` байт, `Content-Type: application/json` | 413 | `about:blank` |
| `Transfer-Encoding: chunked` (без вычитывания потока), `Content-Type: text/plain` (или отсутствует) | 400 | `/errors/bad-request` |
| `Content-Length <= 2097152`, `Content-Type: text/plain` (или отсутствует) | 400 | `/errors/bad-request` |
| `Content-Length <= 2097152` (или `chunked <= 2097152`), `Content-Type: application/json`, битый JSON / пустое тело / JSON-массив или примитив | 400 | `/errors/bad-request` |
| `Content-Length <= 2097152` (или `chunked <= 2097152`), `Content-Type: application/json`, валидный JSON-объект с нарушением схемы, лишним полем или неизвестным query-параметром | 422 | `/errors/validation` |

### REQ-SYS-005. Общие правила разбора и валидации входа (`body`, `query`, `path`)

- **GIVEN** любой входящий запрос к API
- **WHEN** сервер валидирует `body`, `query` и `path`
- **THEN** соблюдаются следующие инварианты:
  - **Строгость типов и запрет лишних полей:** неявные приведения типов в JSON (`"123" → 123`, `true → 1`) запрещены; неизвестные поля в body и query отклоняются с `422` (`detail: "unknown field"`); явный JSON `null` отклоняется с `422`.
  - **Текстовая и структурная безопасность:** во всех строках (включая path-параметры, ключи и значения JSON, query-параметры) запрещены NUL-байт (`\x00`) и некорректные UTF-8 суррогаты (`detail: "must be valid Unicode text"`); запрещены не-конечные числа `NaN`, `Infinity`, `-Infinity`; глубина вложенности JSON-контейнеров ограничена `64` уровнями (`detail: "must not exceed 64 nesting levels"`).
  - **Разбор query-параметров:** `bool` принимает строго `"true"` или `"false"`; `int` принимает строго каноническое ASCII целое (`0` или опциональный `-` с ведущей ненулевой ASCII-цифрой, без пробелов, `+`, `_`, `-0`, ведущих нулей и не-ASCII цифр); повторение скалярного query-параметра отклоняется с `422` (`detail: "must not be repeated"`); списочные параметры передаются повторением ключа (`?k=a&k=b`).
  - **Разбор целочисленных path-параметров:** сегменты ID в пути принимают только канонические ASCII-цифры (`0` или `[1-9][0-9]*`) в диапазоне `0..2147483647` (32-bit `INT`); ведущие нули (`/articles/001`), отрицательные числа, не-ASCII цифры, нечисловые строки и числа `> 2147483647` отклоняются на уровне маршрутизации с `404 about:blank` до входа в обработчик и БД.
  - **JSON Pointer (RFC 6901, [0031](../decisions/0031-list-item-json-pointer-index.md)):** ошибки полей имеют `pointer: "/<field>"`, ошибки элементов списков (включая плоские списки примитивов) — `"/<field>/<index>"` (например `/tags/1`, `/requested_data/0`, `/body/0/content`), ошибки уровня всего запроса — `""`; символы `~` и `/` в сегментах экранируются как `~0` и `~1`.
  - **Видимые символы (`x-not-blank`) и края строк (`x-no-edge-whitespace`):** невидимыми считаются категории Unicode `Zs`, `Zl`, `Zp`, `Cc`, `Cf` и символы-заполнители (`U+034F`, `U+115F`, `U+1160`, `U+17B4`, `U+17B5`, `U+180B..U+180D`, `U+180F`, `U+2800`, `U+3164`, `U+FFA0`, `U+FE00..U+FE0F`, `U+E0100..U+E01EF`); значения из одних невидимых символов (для `x-not-blank`) и с невидимыми символами на краях (для `x-no-edge-whitespace`) отклоняются с `422` без молчаливого тримминга.
  - **HTTP(S) URL:** в полях URL допускаются только схемы `http://` и `https://` с доменом, содержащим минимум одну точку, либо `localhost`, опциональным портом из 1–5 цифр и path/query/fragment без пробелов и управляющих символов; `javascript:`, `data:`, `ftp:` и относительные URL отклоняются с `422` (`"must be a valid http(s) URL"`).
  - **Запрет лишнего тела/query:** методы без параметров и GET-методы отклоняют переданное тело запроса с `422`.

### REQ-SYS-006. Политика CORS (fail-closed) и стандартный `OPTIONS` preflight

- **GIVEN** список разрешённых origin задаётся переменной окружения `CORS_ORIGINS` (разделитель `,`, пробелы по краям обрезаются, пустые элементы отбрасываются)
- **WHEN** `CORS_ORIGINS` не задана или пуста
- **THEN** список разрешённых origin пуст (fail-closed): заголовки `Access-Control-Allow-Origin`, `Access-Control-Allow-Methods` и `Access-Control-Allow-Headers` не выдаются ни одному origin

**Scenario Outline:** обработка обычного запроса и `OPTIONS` preflight при настроенном `CORS_ORIGINS`
- **GIVEN** в `CORS_ORIGINS` разрешён `http://client.test`
- **WHEN** клиент отправляет `GET /openapi.json` или `OPTIONS /users/me` (`Access-Control-Request-Method: PATCH`, `Access-Control-Request-Headers: Authorization`) с заголовком `Origin: <origin>`
- **THEN** на `OPTIONS` возвращается статус `200`/`204` с пустым телом (`b""`, без кастомного JSON, см. [0025](../decisions/0025-native-pydantic-and-drop-options-schema.md))
- **AND** наличие заголовка `Access-Control-Allow-Origin` соответствует `<cors_allowed>`

**Examples:**

| origin | cors_allowed |
|---|---|
| `http://client.test` | `http://client.test` (и `PATCH` в `Allow-Methods`, `Authorization` в `Allow-Headers`) |
| `http://evil.test` | заголовок отсутствует |
| `http://clientXtest` | заголовок отсутствует (точка не трактуется как regex wildcard) |

### REQ-SYS-007. Компактное логирование HTTP-запросов с редакцией тела и ошибок

- **GIVEN** сервер принимает HTTP-запрос на любой API-маршрут
- **WHEN** запрос обработан и сформирован ответ
- **THEN** в `log/server_api.log` записываются метод, путь, имя обработчика, размер тела в байтах (`body_bytes`), отсортированный список до 50 верхнеуровневых ключей JSON без значений (либо маркер `<empty>` / `<non-json-or-invalid>` / `<too-deeply-nested>` / `<payload-too-large>`, без вычитывания не-JSON потока), query-строка (усечённая до 512 символов), время выполнения, HTTP-статус, `actor=<username|anonymous>` и заголовок `Location` (при наличии)
- **AND** значения полей тела, заголовки запроса (включая `Authorization` в любом регистре), токены и пароли в лог не попадают
- **AND** при `status >= 400` для ответов `application/problem+json` в лог пишутся только фиксированные поля `type` (`error_type`) и `title` (`error_title`, с обрезкой до 256 символов), но никогда не пишутся `detail`, `errors` и сырое тело ответа (см. [0030](../decisions/0030-redact-error-response-logs.md))

### REQ-SYS-008. Атомарность API-методов и уровень изоляции `READ COMMITTED`

- **GIVEN** все транзакции API выполняются в MySQL на уровне изоляции `READ COMMITTED`
- **WHEN** выполняется любой API-метод
- **THEN** вся работа с БД идёт в пределах одной транзакции (см. [0009](../decisions/0009-api-atomicity.md))
- **AND** при ответе `2xx` применены все изменения запроса, а при любом ответе `4xx`/`5xx` (включая сбой последней записи в MySQL) транзакция откатывается и не изменяется ни одна строка ни в одной таблице

### REQ-SYS-009. Правила сравнения строк в MySQL (`utf8mb4_0900_ai_ci` и `utf8mb4_0900_bin`)

- **GIVEN** таблицы MySQL 8 используют collation по умолчанию `utf8mb4_0900_ai_ci` (регистро- и диакритико-независимое сравнение, правило `NO PAD`)
- **WHEN** сервер проверяет уникальность или ищет идентификаторы (`username`, `email`, `nickname`, теги, история имён)
- **THEN** равенство и уникальность определяются на стороне MySQL: варианты, различающиеся регистром или диакритикой (`Bob`/`bob`, `Игра`/`игра`, `е`/`ё`), считаются равными, а строки с крайними пробелами считаются разными (`NO PAD`, поэтому для тегов и `nickname` крайние пробельные/невидимые символы запрещены на входе API)
- **AND** служебные enum-колонки типов реакций (`'like'`, `'dislike'`) и типов связей (`'subscription'`, `'blacklist'`) используют бинарную collation `utf8mb4_0900_bin` и `CHECK`-ограничение в MySQL, отклоняющее неканонический регистр, диакритику и хвостовые пробелы (см. [0021](../decisions/0021-unified-subscription-blacklist-tables.md), [0026](../decisions/0026-unified-reaction-tables.md))
