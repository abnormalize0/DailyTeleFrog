# Архитектурные инварианты DailyTeleFrog (`server/`)

Единый источник правил для разработки и ревью. Решения по домену и контрактам — в `decisions/*.md`.

## 1. Жёсткие инварианты (всегда обязательны)

- **Границы слоёв и минимальный diff:** зависимости однонаправленные (`api/routes` → `backend` → `db` → `db/scheme`, контролируется `import-linter`). Не маскируй корневую причину заплатками; перед новой утилитой проверь наличие аналогичной в `src/`. Новые зависимости в `requirements*.txt` — только с явным обоснованием. Не «чинить» осознанно принятые риски из `decisions/0019-accepted-risks-and-open-backlog.md`.
- **Ограничения внутри MySQL (для новых таблиц/колонок):** целостность обеспечивается самой схемой БД (`FOREIGN KEY`, составные `UNIQUE`, `CHECK`, явный `NOT NULL`, строгий `sql_mode`), а не только проверками в Python.
- **Машины состояний:** при 3+ статусах жизненного цикла задавай допустимые переходы одной декларативной таблицей `ALLOWED_TRANSITIONS` и единой функцией перехода.
- **Атомарность, транзакции и физика БД:** API-метод атомарен (`decisions/0009-api-atomicity.md`): `2xx` = все изменения применены, ошибка = `0` строк (`tests/security/e2e/test_atomicity.py`). Для контура Auth и безопасности аккаунта в условиях `READ COMMITTED` обязательны учёт TOCTOU и дедлоков `1213` (единый порядок `FOR UPDATE`/`FOR SHARE`, `lock_user=True`, `tests/security/e2e/test_concurrency.py`); для обычных контентных операций достаточно `READ COMMITTED` и ограничений схемы MySQL (`decisions/0019-accepted-risks-and-open-backlog.md`). Сравнение строк в MySQL (`utf8mb4_0900_ai_ci`) регистро- и диакритико-независимо — проверяй уникальность/равенство в БД (`src/db/scheme/base.py`).
- **Контракт ошибок:** только явный `Status.error(...)` с `ErrorType` (RFC 9457) и понятным сообщением; запрещены тихие фолбэки (`None`/`False` вместо ошибки) и `500` на клиентский ввод. Тесты сверяют полный текст ошибки из докстринга (`assert_error` / `assert_error_status`).
- **Контракт OpenAPI:** при изменении схем или маршрутов обновляй `src/api/schemas/`, `src/api/registry.py` и `server/openapi.json` (`make openapi`, `decisions/0025-native-pydantic-and-drop-options-schema.md`).
- **Тестирование:** 5 категорий тестов (`decisions/0036-test-categories-and-approved-tests.md`): защищённые `tests/spec/`, `tests/security/`, `tests/infra/`, `tests/quality/` + `quality/tests/` (правки только через закоммиченный пользователем `approved_tests.json`) и свободно редактируемая группа `src/**/tests/`. Моки `src.db`, `src.backend`, `sqlalchemy`, `flask` запрещены — используй тестовую MySQL; моки допустимы только для внешних API (`# external-api-mock: <причина>`). В каждой кодовой задаче обязателен негативный/граничный тест; на каждый `api_<метод>_<тип>` — отдельный e2e-тест `test_<метод>_<тип>` в `tests/spec/routes/test_<ресурс>.py`.

## 2. Прагматичные ориентиры (применять по смыслу)

- **`NewType`:** используй там, где в сигнатуре 2+ разных ID или легко перепутать примитивы (`UserId`, `ArticleId`).
- **Functional Core, Imperative Shell:** выноси нетривиальную доменную логику (расчёты, права доступа, валидацию переходов) в чистые функции без Flask/SQLAlchemy, не плодя искусственных обёрток вокруг простого CRUD.
- **Parse, don't validate:** парси внешний ввод на границе API через Pydantic v2 (`src/api/schemas/`, `parse_body`/`parse_query` в `src/api/validation.py`).
