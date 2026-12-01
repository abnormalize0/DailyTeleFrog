"""
Этот файл служит для хранения вспомогательных функций для тестов в tests/routes/*.py:
общих assert-хелперов для ответов сервера и проверки валидации параметров запросов
(`OPTIONS <endpoint>`). Предполагает, что тестовый сервер уже поднят fixture `server`.
"""

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import requests

UserTuple = tuple[str, str, str, str, str, str]
AddUser = Callable[[], UserTuple]


class AddArticle(Protocol):
    """Протокол фикстуры публикации тестовой статьи."""

    def __call__(
        self,
        access_token: str,
        tags: list[str] | None = None,
        preview: dict[str, object] | None = None,
    ) -> int: ...


class TableRow(Protocol):
    """Протокол строки таблицы БД, возвращаемой read_all_rows."""

    def __getattr__(self, name: str) -> object: ...


AddComment = Callable[[str, int], int]
LikeArticle = Callable[[int, str], None]
FailWrite = Callable[[str, str], None]
ReadAllRows = Callable[[], dict[str, Sequence[TableRow]]]

LOCALHOST = "http://127.0.0.1:5000"
# Единый таймаут для HTTP-запросов e2e-тестов: с запасом покрывает искусственные
# задержки SLEEP(0.6) в test_concurrency.py и не даёт тестам зависнуть при сбое сервера.
REQUEST_TIMEOUT_S = 10
SERVER_ROOT = Path(__file__).resolve().parent.parent
# При локальном запуске MVP_PATH обычно не задан, поэтому используется корень
# server/; в Docker переменная задана через --env-file .env и указывает на /app.
WORKDIR = str(Path(os.getenv("MVP_PATH") or SERVER_ROOT) / "test_tmp")

# Вид ошибки -> HTTP-код. Таблица повторяет api/errors.py::ERROR_HTTP_MAP намеренно:
# тесты проверяют контракт с клиентом, а не сверяют код сам с собой.
ERROR_CODES = {
    "bad-request": 400,
    "validation": 422,
    "invalid-token": 401,
    "invalid-credentials": 401,
    "forbidden": 403,
    "not-found": 404,
    "conflict": 409,
    "internal-error": 500,
}

DEFAULT_VALUES = {
    "int": 1,
    "str": "qwerty",
    "dict": {"key": "value"},
    "list": ["tag1", "tag2"],
    "bool": True,
}

WRONG_BODY_VALUES = {
    "int": "f",
    "str": 1,
    "dict": [],
    "list": {},
    "bool": "hehe",
}

# Одиночный суррогат: допустимый JSON, который нельзя записать в UTF-8.
INVALID_TEXT_VALUES = {
    "str": "\ud800",
    "dict": {"key": "\ud800"},
    "list": ["\ud800"],
}

# NUL-байт: валиден в UTF-8, но глобально запрещён во всех входных данных.
NUL_TEXT_VALUES = {
    "str": "a\x00b",
    "dict": {"key": "a\x00b"},
    "list": ["a\x00b"],
}

# Выглядит как пустота, хотя strip оставил бы от этой строки нулевой пробел.
BLANK_TEXT = " \t\n\u00a0\u200b"

# Нарушает все регулярные выражения из схем: управляющий символ \x01 (без \x00,
# чтобы проверка не перехватывалась раньше на этапе валидности текста) и пробел.
PATTERN_MISMATCH = "\x01 @"

# Общий текст ошибки проверки структуры: причины по полям лежат в списке errors.
STRUCTURE_ERROR = "Wrong request parameters structure"

# Единый текст ошибки синтаксически некорректного тела запроса (400).
BAD_BODY_ERROR = "Request body must be a JSON object"

# В query-строке любое значение является строкой, поэтому неверный тип бывает
# только у int и bool, а у списков — только у элементов (см. _wrong_query_value).
WRONG_QUERY_VALUES = {
    "int": "f",
    "bool": "hehe",
}


def assert_ok(answer: requests.Response, code: int = 200) -> None:
    """Проверяет, что ответ сервера успешный.

    Args:
        answer: ответ requests на запрос к серверу.
        code: ожидаемый HTTP-код, по умолчанию 200.

    Returns:
        None
    """
    assert answer.status_code == code, answer.text


def assert_error(answer: requests.Response, error: str, detail: str) -> None:
    """Проверяет, что ответ сервера — ошибка ожидаемого вида в формате Problem Details.

    detail обязателен и сверяется целиком: клиент показывает этот текст человеку, а
    непустой, но бесполезный текст вроде "Unexpected error" иначе прошёл бы проверку.

    Args:
        answer: ответ requests на запрос к серверу.
        error: ожидаемый вид ошибки, ключ ERROR_CODES.
        detail: ожидаемый текст ошибки.

    Returns:
        None
    """
    code = ERROR_CODES[error]
    assert answer.status_code == code, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == f"/errors/{error}", problem
    assert problem["status"] == code, problem
    assert problem["title"], problem
    assert problem["detail"] == detail, problem
    if error == "validation":
        errors = problem.get("errors")
        assert isinstance(errors, list) and errors, problem
        for item in errors:
            assert set(item.keys()) == {"pointer", "detail"}, item
            assert isinstance(item["pointer"], str), item
            assert item["pointer"] == "" or item["pointer"].startswith("/"), item
            assert isinstance(item["detail"], str) and item["detail"].strip(), item
    else:
        assert "errors" not in problem, problem


def auth_headers(access_token: str) -> dict[str, str]:
    """Строит заголовок Authorization: Bearer <access_token> для запроса.

    Args:
        access_token: access token из /auth/login (см. фикстуру add_user).

    Returns:
        dict вида {"Authorization": "Bearer <access_token>"}.
    """
    return {"Authorization": f"Bearer {access_token}"}


def read_server_log() -> str:
    """Читает лог API тестового сервера — так тесты проверяют, что в него не
    попали секреты.

    Args:
        None

    Returns:
        Содержимое лога.
    """
    with open(os.path.join(WORKDIR, "log", "server_api.log")) as log_file:
        return log_file.read()


def read_field(endpoint: str, field: str, access_token: str | None = None) -> object:
    """Читает одно поле через GET-метод с параметром requested_data — так тесты
    проверяют состояние после изменяющего запроса.

    Args:
        endpoint: путь запроса, например "/articles/1/data".
        field: имя запрашиваемого поля.
        access_token: токен вызывающего, если нужен.

    Returns:
        Значение поля.
    """
    headers = auth_headers(access_token) if access_token else None
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": field},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    return answer.json()[field]


def assert_preflight_allows(endpoint: str, method: str) -> None:
    """Проверяет, что CORS-запрос браузера перед method разрешён. PUT, PATCH и
    DELETE браузер без него не отправит, а обычными тестами это не поймать:
    requests ограничений CORS не соблюдает.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод в верхнем регистре.

    Returns:
        None
    """
    answer = requests.options(
        LOCALHOST + endpoint,
        headers={
            "Origin": "http://client.test",
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "Authorization",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert method in answer.headers["Access-Control-Allow-Methods"], answer.headers


def _valid_value(field: dict[str, object]) -> object:
    """Строит корректное значение для параметра.

    Args:
        field: описание параметра из `OPTIONS <endpoint>`.

    Returns:
        Значение, проходящее проверку структуры.
    """
    allowed = field.get("allowed")
    if isinstance(allowed, list) and allowed:
        return allowed[0]
    structure = field.get("structure")
    if isinstance(structure, list) and structure:
        first = structure[0]
        if isinstance(first, dict):
            return [first["name"]]
    if field.get("item_type") == "int":
        item_min = field.get("item_min")
        default_int = DEFAULT_VALUES["int"]
        assert isinstance(default_int, int)
        val = max(default_int, item_min) if isinstance(item_min, int) else default_int
        return [val]
    # requests сериализует bool в query-строку как "True"/"False", а сервер ждёт
    # строчный JSON-формат "true"/"false" (_parse_query_value).
    if field.get("container") == "query" and field["type"] == "bool":
        return "true"
    return DEFAULT_VALUES[str(field["type"])]


def _wrong_query_value(field: dict[str, object]) -> object:
    """Строит значение query-параметра, которое сервер обязан отвергнуть.

    Args:
        field: описание параметра из `OPTIONS <endpoint>`.

    Returns:
        Неверное значение; `None`, если для этого параметра в query-строке
        неверного значения не существует (строки и списки строк).
    """
    if field.get("structure"):
        return ["bogus_field"]
    if field.get("item_type") == "int":
        return ["f"]
    return WRONG_QUERY_VALUES.get(str(field["type"]))


def _too_long_value(field: dict[str, object]) -> object:
    """Строит значение, превышающее ограничение из описания параметра.

    Args:
        field: описание параметра из `OPTIONS <endpoint>`.

    Returns:
        Слишком длинное значение; `None`, если ограничения размера у параметра нет.
    """
    max_length = field.get("max_length")
    if isinstance(max_length, int):
        return "x" * (max_length + 1)
    item_max_length = field.get("item_max_length")
    if isinstance(item_max_length, int):
        return ["x" * (item_max_length + 1)]
    max_bytes = field.get("max_bytes")
    if isinstance(max_bytes, int):
        text = "x" * (max_bytes + 1)
        return {"key": text} if field["type"] == "dict" else text
    return None


def _to_query_params(
    raw: dict[str, object],
) -> dict[str, str | int | float | list[str | int | float] | None]:
    result: dict[str, str | int | float | list[str | int | float] | None] = {}
    for k, v in raw.items():
        if v is None or isinstance(v, (str, int, float)):
            result[k] = v
        elif isinstance(v, list):
            result[k] = [x if isinstance(x, (str, int, float)) else str(x) for x in v]
        else:
            result[k] = str(v)
    return result


def _assert_rejected(
    endpoint: str,
    method: str,
    key: str,
    params: dict[str, object],
    name: str,
    reason: str,
    extra: dict[str, dict[str, object]] | None = None,
) -> None:
    """Отправляет запрос и проверяет, что сервер отверг параметр name с кодом 422 и
    объяснил причину.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.
        key: аргумент requests для параметров: "params" (query) или "json" (тело).
        params: параметры запроса.
        name: имя параметра, на который должен пожаловаться сервер.
        reason: начало ожидаемой причины; целиком она зависит от ограничений поля.
        extra: дополнительные аргументы для requests.request (например, лишнее тело
            или query-параметры в пару к основному контейнеру).

    Returns:
        None
    """
    assert key in ("params", "json"), f"Unexpected key: {key}"
    assert extra is None or set(extra.keys()) <= {
        "params",
        "json",
    }, f"Unexpected extra keys: {extra}"
    raw_query = params if key == "params" else (extra.get("params") if extra else None)
    json_body = params if key == "json" else (extra.get("json") if extra else None)
    answer = requests.request(
        method,
        LOCALHOST + endpoint,
        params=_to_query_params(raw_query) if raw_query is not None else None,
        json=json_body,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", STRUCTURE_ERROR)
    details = {error["pointer"]: error["detail"] for error in answer.json()["errors"]}
    assert details.get(f"/{name}", "").startswith(reason), answer.text


def _wrong_value_reason(field: dict[str, object], is_query: bool) -> str:
    """Определяет, как сервер объясняет значение, неверное по типу.

    Args:
        field: описание параметра из `OPTIONS <endpoint>`.
        is_query: параметр передаётся в query-строке.

    Returns:
        Начало ожидаемой причины. В query-строке список всегда остаётся списком,
        поэтому там неверным оказывается элемент, а не сам параметр.
    """
    if is_query and field.get("structure"):
        return "must be one of"
    if is_query and field.get("item_type"):
        return f"must contain {field['item_type']}"
    return f"must be {field['type']}"


def _check_body_is_required(endpoint: str, method: str) -> None:
    """Проверяет, что тело, не являющееся JSON-объектом, пустое тело или запрос без
    подходящего Content-Type дают 400 /errors/bad-request для всех методов с JSON-телом,
    включая методы без обязательных полей.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.

    Returns:
        None
    """
    for body in ("{broken", "[1, 2]", '"str"', "123", "true", "null", ""):
        answer = requests.request(
            method,
            LOCALHOST + endpoint,
            data=body,
            headers={"Content-Type": "application/json"},
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "bad-request", BAD_BODY_ERROR)
    for headers in ({"Content-Type": "text/plain"}, None):
        answer = requests.request(
            method,
            LOCALHOST + endpoint,
            data='{"a": 1}',
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "bad-request", BAD_BODY_ERROR)


def _check_field_type_and_length(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
    is_query: bool,
) -> None:
    """Проверяет отклонение неверного типа, превышения длины, пустоты и min_length.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.
        key: аргумент requests ("params" или "json").
        valid: словарь валидных значений всех полей.
        field: описание проверяемого параметра из `OPTIONS`.
        is_query: признак query-параметра.

    Returns:
        None
    """
    name = str(field["name"])
    field_type = str(field["type"])
    wrong = _wrong_query_value(field) if is_query else WRONG_BODY_VALUES[field_type]
    if wrong is not None:
        reason = _wrong_value_reason(field, is_query)
        _assert_rejected(endpoint, method, key, {**valid, name: wrong}, name, reason)
    too_long = _too_long_value(field)
    if too_long is not None:
        reason = (
            "items must be at most" if "item_max_length" in field else "must be at most"
        )
        _assert_rejected(endpoint, method, key, {**valid, name: too_long}, name, reason)
    if field.get("not_blank"):
        blank = BLANK_TEXT if field_type == "str" else {}
        _assert_rejected(
            endpoint, method, key, {**valid, name: blank}, name, "must not be blank"
        )
    if field.get("item_not_blank"):
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: ["tag", BLANK_TEXT]},
            name,
            "items must not be blank",
        )
    min_length = field.get("min_length")
    if isinstance(min_length, int):
        too_short = "x" * (min_length - 1)
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: too_short},
            name,
            f"must be at least {min_length} characters",
        )


def _check_field_patterns_and_items(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
) -> None:
    """Проверяет ограничения pattern, item_pattern, max_items и item_min для поля.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.
        key: аргумент requests ("params" или "json").
        valid: словарь валидных значений всех полей.
        field: описание проверяемого параметра из `OPTIONS`.

    Returns:
        None
    """
    name = str(field["name"])
    if "pattern" in field:
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: PATTERN_MISMATCH},
            name,
            str(field["pattern_reason"]),
        )
    if "item_pattern" in field:
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: ["tag", PATTERN_MISMATCH]},
            name,
            str(field["item_pattern_reason"]),
        )
    max_items = field.get("max_items")
    if isinstance(max_items, int):
        valid_val = _valid_value(field)
        assert isinstance(valid_val, list) and valid_val
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: [valid_val[0]] * (max_items + 1)},
            name,
            f"must contain at most {max_items} items",
        )
    item_min = field.get("item_min")
    if isinstance(item_min, int):
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: [item_min - 1]},
            name,
            f"items must be at least {item_min}",
        )


def _check_field_text_and_presence(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
    is_query: bool,
) -> None:
    """Проверяет невалидный Unicode, NUL, allowed, дубли query-параметров и required.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.
        key: аргумент requests ("params" или "json").
        valid: словарь валидных значений всех полей.
        field: описание проверяемого параметра из `OPTIONS`.
        is_query: признак query-параметра.

    Returns:
        None
    """
    name = str(field["name"])
    field_type = str(field["type"])
    # В query-строке суррогата быть не может: её декодирует сам Flask.
    invalid_text = INVALID_TEXT_VALUES.get(field_type)
    if invalid_text is not None and not is_query:
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: invalid_text},
            name,
            "must be valid Unicode text",
        )
    nul_text = NUL_TEXT_VALUES.get(field_type)
    if nul_text is not None:
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: nul_text},
            name,
            "must be valid Unicode text",
        )
    if "allowed" in field:
        bogus = "bogus_value" if field_type == "str" else -999999
        _assert_rejected(
            endpoint, method, key, {**valid, name: bogus}, name, "must be one of"
        )
    if is_query and field_type != "list":
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: [valid[name], valid[name]]},
            name,
            "must not be repeated",
        )
    if field["is_required"]:
        without_field = {k: v for k, v in valid.items() if k != name}
        _assert_rejected(endpoint, method, key, without_field, name, "is required")


def check_endpoint_structure(endpoint: str, method: str) -> None:
    """Запрашивает описание параметров через `OPTIONS <endpoint>` и проверяет, что
    метод отвергает с понятной причиной неверный тип, нарушение ограничений,
    невалидный Unicode в каждом параметре, неизвестные поля, повторение скалярных
    query-параметров, отсутствие обязательных и тело, не являющееся JSON-объектом.

    Args:
        endpoint: путь запроса.
        method: "get", "post", "put", "patch" или "delete".

    Returns:
        None
    """
    structure = requests.options(
        LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S
    ).json()[method]
    if not structure:
        for key in ("params", "json"):
            _assert_rejected(
                endpoint,
                method,
                key,
                {"unknown_field": "unexpected"},
                "unknown_field",
                "unknown field",
            )
        return

    is_query = structure[0]["container"] == "query"
    key = "params" if is_query else "json"
    other_key = "json" if is_query else "params"
    valid = {field["name"]: _valid_value(field) for field in structure}

    if not is_query:
        _check_body_is_required(endpoint, method)

    _assert_rejected(
        endpoint,
        method,
        key,
        {**valid, "unknown_field": "unexpected"},
        "unknown_field",
        "unknown field",
    )
    _assert_rejected(
        endpoint,
        method,
        key,
        valid,
        "unknown_field",
        "unknown field",
        extra={other_key: {"unknown_field": "unexpected"}},
    )

    for field in structure:
        _check_field_type_and_length(endpoint, method, key, valid, field, is_query)
        _check_field_patterns_and_items(endpoint, method, key, valid, field)
        _check_field_text_and_presence(endpoint, method, key, valid, field, is_query)
