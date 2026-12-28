---
name: "dailytelefrog-new-api-method"
description: "Use when adding a new API method (endpoint) to the DailyTeleFrog backend (server/app/api/routes/), or when changing the parameters or response of an existing one."
---

# Новый API-метод в DailyTeleFrog

Общие правила проекта (только `server/`, простота, типизация, комментарии на русском) берутся из скила `dailytelefrog-backend`. Перед началом просмотри журнал решений по области `api` (скил `dailytelefrog-decisions`).

## 1. Слои

- `server/app/api/schemas/<ресурс>.py` хранит типизированные Pydantic v2 схемы запросов и ответов (`StrictBodyModel`, `StrictQueryModel`, `ApiResponseModel`).
- `server/app/api/routes/<ресурс>.py` регистрирует `RouteContract` в `app/api/registry.py`, принимает запрос (`parse_body`/`parse_query`/`require_no_params`), открывает сессию, делает `commit` или `rollback` и сериализует успешный JSON-ответ через Pydantic-модель ответа (`model_dump(mode="json")`). Общий `app` и переиспользуемые хелперы (`parse_body`, `parse_query`, `require_auth` и т.п.) — в `server/app/api/shared.py` и `server/app/api/validation.py`.
- `server/app/backend.py` собирает логику из нескольких вызовов `db` (см. `get_article`).
- `server/app/db/*.py` работает с отдельными запросами к таблицам и возвращает `(Status, данные)`.

Если логика укладывается в один вызов `db`, отдельную функцию в `backend.py` не заводи. Новую функцию в `db` добавляй, только если нужного запроса ещё нет.

## 2. Имена

Имя строится из пути без параметров. Для пути `/articles/{id}/like` и типа запроса PUT:
- метод в `app/api/routes/articles_like.py`: `api_articles_like_put` (префикс `api_` обязателен);
- `operation_id` в `RouteContract`: `articles_like_put`;
- схемы запроса/ответа в `app/api/schemas/<ресурс>.py` (если у метода есть параметры или JSON-ответ): `ArticlesLikePutRequest` / `ArticlesLikePutResponse`;
- тест в `tests/spec/routes/test_articles_like.py`: `test_articles_like_put` (файл теста — с префиксом `test_`, обязательным для обнаружения pytest).

Путь, который заканчивается идентификатором (`/articles/{id}`), получает суффикс `_item`: `articles_item.py`, `api_articles_item_get`. Ресурсы называются во множественном числе.

## 3. Шесть мест и один порядок

Каждый новый метод добавляется сразу в:
1. `server/app/api/schemas/<ресурс>.py`: Pydantic-схемы запроса и ответа (если у метода есть параметры или JSON-ответ);
2. `server/app/api/routes/<ресурс>.py`: регистрация `RouteContract` и сам метод (новый файл, если для этого пути его ещё нет);
3. `server/openapi.json`: обновляется командой `make openapi`;
4. `server/tests/spec/routes/test_<ресурс>.py`: свой отдельный e2e-тест (тот же `<ресурс>`, что и в п.2, но с обязательным для pytest префиксом `test_` в имени файла);
5. `server/app/backend.py` и/или `server/app/db/*.py`: при необходимости;
6. `server/specs/{domain}.md`: обновление канонической поведенческой спецификации домена (`REQ-ID`, сценарии `GIVEN / WHEN / THEN` / `Scenario Outline`, см. `server/specs/README.md`).

Если метод делит путь с уже существующим (например второй метод на `/users/me`), он идёт в тот же файл ресурса, а не в новый. Новый файл ресурса в `app/api/routes/` нужно также подключить в `app/api/routes/__init__.py`. Порядок методов одинаков в файле ресурса, `registry.py`-регистрациях, тестах и документации. Новый метод вставляй в одну и ту же позицию во всех файлах, рядом с методами того же пути.

## 4. Декораторы

На каждом методе стоят ровно эти декораторы в этом порядке:

```python
@app.route("/articles/<int:article_id>/like", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_like_put(article_id: int):
```

`safe_api` и `log_request` импортируются из `app/api/decorators.py`, `log.timer` — из `app/log.py`. `@safe_api` обязан стоять внутри `@log_request` и `@log.timer`: при необработанном исключении он логирует traceback и возвращает 500 `UnexpectedError`, после чего внешние декораторы всё равно записывают время выполнения и `Result: 500 ...`.

## 5. Шаблон тела метода

Шаги идут в таком порядке (образец — `api_articles_post`):
1. `parse_body(<СхемаЗапроса>)`, `parse_query(<СхемаQuery>)` или `require_no_params()`. Функции `parse_*` возвращают `(модель, ошибка)`. Если ошибка есть, сразу верни её: это готовый ответ 400 (для невалидного JSON-тела) или 422 (для ошибок полей). Значения по умолчанию для необязательных полей задаются прямо в Pydantic-модели (для PATCH используй `model_dump(by_alias=True, exclude_unset=True)`, чтобы отсутствие поля значило «не менять»).
2. Остальные проверки параметров, которые можно сделать без БД, через `error_response(ErrorType.<вид>, "текст", errors=...)` (для `InvalidParameters` список `errors` вида `[{"pointer": "/...", "detail": "..."}]` обязателен).
3. Сессия `with get_session() as session:`, затем `require_auth` или `optional_auth`, вызов `backend`/`db`. При ошибке `session.rollback()` и `return problem_response(status)` (импортируется из `..shared` / `app/api/errors.py`), при успехе `session.commit()`. Метод атомарен (см. `decisions/0009-api-atomicity.md`): при ответе 2xx применены все изменения, при любом другом ответе не изменилась ни одна строка. Поэтому на запрос приходится одна сессия и один `commit`, а `backend` и `db` делают только `flush`. Проверка перед записью не защищает от параллельного запроса: строку-связь добавляй через `rows.add_if_missing`, а уникальное значение защищай перехватом `IntegrityError` при `flush`. Для взаимоисключающих контентных связей используй единую таблицу с составным PK, `CHECK` и атомарным `INSERT ... ON DUPLICATE KEY UPDATE` (см. `decisions/0021-unified-subscription-blacklist-tables.md`); строгие строковые блокировки (`lock_user=True`, `FOR UPDATE`/`FOR SHARE` в едином порядке по БД до любых записей) применяются в контуре Auth и безопасности аккаунта (см. `decisions/0019-accepted-risks-and-open-backlog.md`, §1.1).
4. Успешный ответ: сериализация через Pydantic-модель ответа (`Model(...).model_dump(mode="json")` / `Model.model_validate(data).model_dump(mode="json", exclude_unset=True)`) для 200/201 (`return body, 201, {"Location": ...}`) или `return "", 204`.

## 6. Формат запроса и ответа

Метод следует классическому REST (см. `dailytelefrog-backend`, раздел «Формат API»):
- идентификатор ресурса в пути, параметры GET в query-строке, данные POST/PUT/PATCH в JSON-теле;
- HTTP-код задаётся `ErrorType`: 400 `BadRequest`, 422 `InvalidParameters` (с обязательным `errors: [{"pointer", "detail"}]`), 401 `InvalidToken` и `InvalidCredentials`, 403 `Forbidden`, 404 `NotFound`, 409 `Conflict`, 500 `UnexpectedError`, 503 `ServiceUnavailable`;
- PUT и DELETE идемпотентны: повторный вызов даёт тот же результат и ту же успешную реакцию;
- каждое значение, которое попадает в БД, имеет предел в нативной Pydantic-схеме (`app/api/schemas/`, см. `decisions/0025-native-pydantic-and-drop-options-schema.md` и `decisions/0032-content-limits-blocks-and-server-preview.md`): `Field(max_length=...)` для `String(n)` (берётся из колонки `db/scheme` через `_col_length`) и списков, `Annotated[..., Field(max_length=...)]` для элементов списков, а для `Text`/`MEDIUMTEXT` — структурные лимиты, гарантирующие попадание в предел MySQL (`65 535` / `16 777 215` байт, как `ARTICLE_BODY_MAX_BLOCKS` × `ARTICLE_BLOCK_CONTENT_MAX_LENGTH` и `ARTICLE_PREVIEW_*_MAX_LENGTH` в `app/api/schemas/base.py`), либо явный байтовый лимит с расширением OpenAPI `x-max-bytes` для неструктурированных полей. Иначе длинное значение вернётся как 500;
- содержимое, которое не может быть пустым или содержать крайние пробелы, проверяется валидаторами из `app/api/schemas/base.py` (`x-not-blank`, `x-no-edge-whitespace`, например `make_not_blank_validator`, `TagItem`, `TagScalar`, `TagFilterItem`), а поля с форматом получают `Field(min_length=..., pattern=...)` (человекочитаемые причины паттернов регистрируются в `PATTERN_REASONS` в `app/api/schemas/base.py`, см. `decisions/0007-input-rules.md`). Новые поля учётной записи используют общие константы правил из `app/api/schemas/base.py`, чтобы PATCH и регистрация проверяли одно и то же.

## 7. Докстринг метода

По образцу `api_articles_post`: одна строка о том, что делает метод, затем разделы:
- **Принимает**: каждый параметр с типом, обязательностью и смыслом;
- **Отдает**: поля ответа и когда они присутствуют;
- **Ошибки**: каждая ошибка с HTTP-кодом, `type` и условием;
- **Контракт**: что меняется в БД, что метод сознательно не проверяет и какие случаи не считаются ошибкой.

## 8. Тест

Отдельный `test_<имя>` в `server/tests/spec/routes/test_<ресурс>.py` по образцу `test_articles_like_put` (в `tests/spec/routes/test_articles_like.py`):
1. `check_endpoint_structure(endpoint, method)` из `tests/helpers.py`: проверяет, что метод с понятной причиной отклоняет запрос без обязательных полей, с неверными типами, со слишком длинными значениями, с невалидным Unicode и с телом, которое не является JSON-объектом.
2. Подготовка данных через fixtures из `tests/conftest.py` (`add_user`, `add_article` и т.п., объяви их параметрами тестовой функции).
3. Успешный сценарий: `assert_ok(answer, <код>)`.
4. Каждая ошибка из раздела «Ошибки» докстринга: `assert_error(answer, "<вид>", "<текст>")` проверяет код, формат Problem Details и текст `detail` целиком. Клиент показывает этот текст человеку, поэтому он должен объяснять, что пошло не так. Новая логика в `backend` и `db` проверяется и unit-тестом в папке `tests/` рядом с модулем, с успешным и ошибочными сценариями.
5. Результат проверяется не только ответом, но и состоянием: сделай запрос другим методом (например, `read_field("/articles/1/data", "likes")`) и убедись, что данные действительно изменились. Для PUT и DELETE проверь идемпотентность повторным вызовом.
6. Для новых PUT, PATCH и DELETE вызови `assert_preflight_allows(endpoint, method)`: браузер не отправит такой запрос без разрешения CORS.
7. Если метод делает две записи или больше, добавь тест в `tests/security/e2e/test_atomicity.py`: `fail_write` ломает последнюю запись, а `read_all_rows()` до и после запроса показывает, что данные не изменились. Записи внутри одного `flush` упорядочивает SQLAlchemy, поэтому в таком случае проверяй сбой каждой из них.
8. Для операций контура Auth и безопасности аккаунта (и других операций со строгими блокировками/уникальными ключами из `decisions/0019-accepted-risks-and-open-backlog.md`, §1.1) добавь детерминированный тест в `tests/security/e2e/test_concurrency.py` (для гарантированного пересечения транзакций используй синхронизацию в MySQL через триггеры/блокировки, а не только случайные повторы), а код в `db` проверь unit-тестом на гонку через `open_snapshot` и `commit_rows`.

Каждый блок проверок начинай с комментария «# Проверка, что …», как в существующих тестах. В докстринге или комментарии теста указывай покрываемые `REQ-ID` из `server/specs/{domain}.md` (например, `REQ-ART-001`), чтобы связать проверку с требованием спецификации.

## 9. Проверка в конце

Прогони все unit- и e2e-тесты (`make test` из `server/`) и убедись, что они проходят без ошибок. Если прогнать тесты не удалось, прямо скажи об этом и не считай задачу готовой.
