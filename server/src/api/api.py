"""
Этот файл служит точкой сборки API: подключает общий Flask-app и хелперы из
`shared.py`, регистрирует все методы через импорт пакета `routes` и запускает
сервер.

API устроено по классическому REST (см. decisions/0004-rest-api.md).
Пометка для добавления нового API метода:
1. Названия методов формируются следующим образом: api_%METHOD_NAME%_%REQUEST_TYPE%
Префикс api_ обязателен. Остальная часть названия метода позволяет избежать
дублирования названий функций.
2. Для каждого метода должен присутствовать e2e-тест в файле
/server/tests/routes/test_%RESOURCE%.py, Pydantic-схемы в /server/src/api/schemas/
и контракт в /server/src/api/registry.py (после правки — `make openapi`).
3. Личность вызывающего определяется access token'ом из заголовка
Authorization: Bearer <token> (см. require_auth/optional_auth), а не полем
username в теле запроса. Внутри слоёв backend/db неавторизованный пользователь
обозначается значением `None` (см. decisions/0008-anonymous-user.md) — это деталь
реализации, наружу (клиенту) она не передаётся.
4. Метод отвечает настоящим HTTP-кодом. Тело успешного ответа содержит только
данные, ошибка отдаётся в формате Problem Details (см. api/errors.py и
request_status.py).
5. Последовательность API методов должна быть одинаковой для файла метода,
документации, тестов и запросов OPTIONS.
6. Каждый запрос должен быть декорирован в строгом порядке:
`@app.route(...)` → `@log_request` → `@log.timer(config.log_server_api)` → `@safe_api`.
`@safe_api` стоит внутри, чтобы при необработанном исключении он превратил сбой в
500-ответ с traceback в логе, а внешние `@log.timer` и `@log_request` всё равно
записали время выполнения и `Result: 500 ...`. Логгирование аргументов облегчает
поиск проблем, а таймер даёт конкретные значения времени выполнения запроса.
7. Параметры GET передаются в query-строке, данные POST/PUT/PATCH — в JSON-теле,
идентификатор ресурса — в пути.
8. Метод атомарен: при ответе 2xx применены все изменения, при любом другом ответе
не изменилась ни одна строка (см. decisions/0009-api-atomicity.md).
Новый метод добавляется в src/api/routes/ в свой отдельный файл (или в файл
уже существующего ресурса, если метод делит с ним путь) и регистрируется
автоматически через импорт пакета routes ниже.
"""

import os

from . import api_info, routes, shared

# Явный реэкспорт `routes` сохраняет side-effect импорт маршрутов видимым для
# статических AST-проверок (`cycle_check.py`, `import-linter`) без директив подавления.
__all__ = ["routes", "run_server"]

api_info.register_options_routes(shared.app)


def run_server(server_mode: str = "production") -> None:
    """Запускает Flask-сервер, выбрав URL базы данных из переменных окружения.

    Args:
        server_mode: "production" или "test".

    Returns:
        None
    """
    env_name = "MVP_DB_URL_TEST" if server_mode == "test" else "MVP_DB_URL_PRODUCTION"
    url = os.getenv(env_name)
    if not url:
        raise RuntimeError(f"{env_name} is not set")
    shared.init_db(url)
    shared.app.run(host="0.0.0.0", port=5000)
