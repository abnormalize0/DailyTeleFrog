"""
Этот файл служит для хранения вспомогательных функций для e2e-тестов в
tests/spec/routes/*.py и tests/security/e2e/*.py:
общих assert-хелперов для ответов сервера и проверки валидации параметров запросов
по OpenAPI 3.1 спецификации (`GET /openapi.json`). Предполагает, что тестовый
сервер уже поднят fixture `server`.
"""

from collections.abc import Callable, Mapping, Sequence
import os
from pathlib import Path
import re
from typing import Protocol

import requests
from sqlalchemy.engine.row import Row

from src.api.schemas.base import (
    OPTIONAL_URL_PATTERN,
    PATTERN_REASONS,
    URL_PATTERN,
)

# Типы фикстур из tests/conftest.py для строгой аннотации e2e-тестов.
AddUserFixture = Callable[[], tuple[str, str, str, str, str, str]]
AddCommentFixture = Callable[[str, int], int]
LikeArticleFixture = Callable[[int, str], None]
FailWriteFixture = Callable[[str, str], None]
ReadAllRowsFixture = Callable[[], dict[str, Sequence[Row[tuple[object, ...]]]]]


class AddArticleFixture(Protocol):
    """Сигнатура фикстуры публикации тестовой статьи с опциональными параметрами."""

    def __call__(
        self,
        access_token: str,
        tags: Sequence[str] | None = None,
        preview_text: str | None = None,
        preview_image: str | None = None,
        body: Sequence[Mapping[str, object]] | None = None,
    ) -> int: ...


LOCALHOST = "http://127.0.0.1:5000"
# Единый таймаут HTTP-запросов e2e-тестов: не даёт тестам зависнуть при сбое сервера.
REQUEST_TIMEOUT_S = 10
SERVER_ROOT = Path(__file__).resolve().parent.parent
# При локальном запуске MVP_PATH обычно не задан, поэтому используется корень
# server/; в Docker переменная передаётся роли server-test через
# deployment/scoped_env.py и указывает на /app.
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
    "too-many-requests": 429,
    "internal-error": 500,
    "service-unavailable": 503,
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


def assert_error(
    answer: requests.Response,
    error: str,
    detail: str,
    errors: Sequence[Mapping[str, str]] | None = None,
) -> None:
    """Проверяет, что ответ сервера — ошибка ожидаемого вида в формате Problem Details.

    detail обязателен и сверяется целиком: клиент показывает этот текст человеку, а
    непустой, но бесполезный текст вроде "Unexpected error" иначе прошёл бы проверку.
    Если передан `errors`, для `error == "validation"` дополнительно сверяется
    точный список элементов `problem["errors"]` (`pointer` и `detail`), без лишних
    или отсутствующих ошибок.

    Args:
        answer: ответ requests на запрос к серверу.
        error: ожидаемый вид ошибки, ключ ERROR_CODES.
        detail: ожидаемый текст ошибки.
        errors: опциональный ожидаемый список ошибок валидации
            `[{"pointer": ..., "detail": ...}]` (допустим только при
            `error == "validation"`).

    Returns:
        None
    """
    if errors is not None and error != "validation":
        raise ValueError("errors parameter is only valid for error='validation'")
    code = ERROR_CODES[error]
    assert answer.status_code == code, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == f"/errors/{error}", problem
    assert problem["status"] == code, problem
    assert problem["title"], problem
    assert problem["detail"] == detail, problem
    if error == "validation":
        actual_errors = problem.get("errors")
        assert isinstance(actual_errors, list) and actual_errors, problem
        for item in actual_errors:
            assert set(item.keys()) == {"pointer", "detail"}, item
            assert isinstance(item["pointer"], str), item
            assert item["pointer"] == "" or item["pointer"].startswith("/"), item
            assert isinstance(item["detail"], str) and item["detail"].strip(), item
        if errors is not None:
            expected_errors = [dict(item) for item in errors]
            assert actual_errors == expected_errors, problem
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


def assert_preflight_allows(
    endpoint: str, method: str, origin: str = "http://client.test"
) -> None:
    """Проверяет, что CORS-запрос браузера перед method разрешён. PUT, PATCH и
    DELETE браузер без него не отправит, а обычными тестами это не поймать:
    requests ограничений CORS не соблюдает.

    Проверяет полный контракт CORS preflight (см. decisions/0025): статус
    200/204, пустое тело ответа, точный `Access-Control-Allow-Origin`, точный
    метод в `Access-Control-Allow-Methods` и разрешение `Authorization`
    (регистронезависимо или `*`) в `Access-Control-Allow-Headers`.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод в верхнем регистре.
        origin: разрешённый origin запроса; по умолчанию соответствует
            `CORS_ORIGINS` тестового сервера в `tests/conftest.py`.

    Returns:
        None
    """
    answer = requests.options(
        LOCALHOST + endpoint,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "Authorization",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert answer.status_code in (200, 204), (
        answer.status_code,
        answer.headers,
        answer.content,
    )
    assert answer.content == b"", answer.content
    assert answer.headers.get("Access-Control-Allow-Origin") == origin, answer.headers
    allowed_methods = {
        item.strip().upper()
        for item in answer.headers.get("Access-Control-Allow-Methods", "").split(",")
        if item.strip()
    }
    assert method.upper() in allowed_methods, answer.headers
    allowed_headers = {
        item.strip().lower()
        for item in answer.headers.get("Access-Control-Allow-Headers", "").split(",")
        if item.strip()
    }
    assert "authorization" in allowed_headers or "*" in allowed_headers, answer.headers


def _valid_value(field: dict[str, object]) -> object:
    """Строит корректное значение для параметра.

    Args:
        field: описание параметра, извлечённое из `GET /openapi.json`.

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
    if field.get("item_valid") is not None:
        return [field["item_valid"]]
    if field.get("pattern") in (URL_PATTERN, OPTIONAL_URL_PATTERN):
        return "https://example.com/resource"
    # requests сериализует bool в query-строку как "True"/"False", а сервер ждёт
    # строчный JSON-формат "true"/"false" (_parse_query_value).
    if field.get("container") == "query" and field["type"] == "bool":
        return "true"
    return DEFAULT_VALUES[str(field["type"])]


def _wrong_query_value(field: dict[str, object]) -> object:
    """Строит значение query-параметра, которое сервер обязан отвергнуть.

    Args:
        field: описание параметра, извлечённое из `GET /openapi.json`.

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
        field: описание параметра, извлечённое из `GET /openapi.json`.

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


QueryScalar = str | bytes | int | float
QueryParamValue = QueryScalar | Sequence[QueryScalar] | None


def _as_query_params(
    raw: dict[str, object] | None,
) -> dict[str, QueryParamValue] | None:
    """Сужает словарь query-параметров до типов, ожидаемых `requests.request`."""
    if raw is None:
        return None
    normalized: dict[str, QueryParamValue] = {}
    for k, v in raw.items():
        if v is None or isinstance(v, (str, bytes, int, float)):
            normalized[k] = v
        elif isinstance(v, list):
            normalized[k] = [
                item if isinstance(item, (str, bytes, int, float)) else str(item)
                for item in v
            ]
        else:
            normalized[k] = str(v)
    return normalized


def _assert_rejected(
    endpoint: str,
    method: str,
    key: str,
    params: dict[str, object],
    name: str,
    reason: str,
    extra: dict[str, dict[str, object]] | None = None,
    pointer: str | None = None,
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
        pointer: ожидаемый JSON Pointer ошибки; по умолчанию `/{name}`.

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
        params=_as_query_params(raw_query),
        json=json_body,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", STRUCTURE_ERROR)
    details = {error["pointer"]: error["detail"] for error in answer.json()["errors"]}
    expected_pointer = pointer if pointer is not None else f"/{name}"
    assert details.get(expected_pointer, "").startswith(reason), answer.text


def _assert_field_accepted(
    endpoint: str,
    method: str,
    key: str,
    params: dict[str, object],
    name: str,
) -> None:
    """Проверяет, что значение поля не вызывает ошибку валидации 422 по этому полю.

    Запрос отправляется без авторизации, поэтому защищённые ручки вернут 401,
    а ручки с другими синтетическими query-полями (например, `cursor`) могут
    вернуть 422 на другое поле — главное, чтобы в `errors` не было `/{name}`
    и `/{name}/...`.
    """
    raw_query = params if key == "params" else None
    json_body = params if key == "json" else None
    answer = requests.request(
        method,
        LOCALHOST + endpoint,
        params=_as_query_params(raw_query),
        json=json_body,
        timeout=REQUEST_TIMEOUT_S,
    )
    if answer.status_code == 422:
        assert_error(answer, "validation", STRUCTURE_ERROR)
        pointers = {error["pointer"] for error in answer.json()["errors"]}
        prefix = f"/{name}/"
        assert f"/{name}" not in pointers and not any(
            p.startswith(prefix) for p in pointers
        ), answer.text
        return
    assert answer.status_code < 500 and answer.status_code != 400, answer.text


def _wrong_value_reason(field: dict[str, object], is_query: bool) -> str:
    """Определяет, как сервер объясняет значение, неверное по типу.

    Args:
        field: описание параметра, извлечённое из `GET /openapi.json`.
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


def _edge_whitespace_scenarios(
    field: dict[str, object],
) -> tuple[list[tuple[object, str, str]], list[object]]:
    """Строит список сценариев `x-no-edge-whitespace` для поля из OpenAPI.

    Returns:
        Пара `(rejected_cases, accepted_values)`, где каждый элемент
        `rejected_cases` — `(bad_value, expected_pointer, expected_reason)`,
        а `accepted_values` — допустимые значения с внутренним пробелом.
    """
    name = str(field["name"])
    rejected: list[tuple[object, str, str]] = []
    accepted: list[object] = []
    if field.get("no_edge_whitespace"):
        for bad_value in (" tag", "tag "):
            rejected.append(
                (
                    bad_value,
                    f"/{name}",
                    "must not have leading or trailing whitespace",
                )
            )
        accepted.append("tag name")
    if field.get("item_no_edge_whitespace"):
        for bad_item in (" tag", "tag "):
            rejected.append(
                (
                    ["tag", bad_item],
                    f"/{name}/1",
                    "items must not have leading or trailing whitespace",
                )
            )
        accepted.append(["tag", "tag name"])
    return rejected, accepted


def _check_edge_whitespace_rules(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
    name: str,
) -> None:
    """Проверяет `x-no-edge-whitespace` для строки и элемента списка (левый/правый
    край отклоняются с 422, внутренний пробел допустим).
    """
    rejected, accepted = _edge_whitespace_scenarios(field)
    for bad_value, expected_pointer, reason in rejected:
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: bad_value},
            name,
            reason,
            pointer=expected_pointer,
        )
    for ok_value in accepted:
        _assert_field_accepted(endpoint, method, key, {**valid, name: ok_value}, name)


def _check_list_bounds_rules(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
    name: str,
) -> None:
    """Проверяет ограничения размера списка (`min_items`, `max_items`) и `item_min`."""
    min_items = field.get("min_items")
    if isinstance(min_items, int) and min_items > 0:
        unit = "item" if min_items == 1 else "items"
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: []},
            name,
            f"must contain at least {min_items} {unit}",
        )
    max_items = field.get("max_items")
    if isinstance(max_items, int):
        valid_val = _valid_value(field)
        assert isinstance(valid_val, list)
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
            pointer=f"/{name}/0",
        )


def _check_field_rules(
    endpoint: str,
    method: str,
    key: str,
    valid: dict[str, object],
    field: dict[str, object],
    is_query: bool,
) -> None:
    """Проверяет отклонение неверного типа, ограничений длины/шаблона/списка,
    невалидного Unicode/NUL, allowed, дублей query-параметров и required для поля.

    Args:
        endpoint: путь запроса.
        method: HTTP-метод.
        key: аргумент requests ("params" или "json").
        valid: словарь валидных значений всех полей.
        field: описание проверяемого параметра, извлечённое из `GET /openapi.json`.
        is_query: признак query-параметра.

    Returns:
        None
    """
    name = str(field["name"])
    field_type = str(field["type"])
    wrong = _wrong_query_value(field) if is_query else WRONG_BODY_VALUES[field_type]
    wrong_pointer = (
        f"/{name}/0"
        if is_query and (field.get("structure") or field.get("item_type") == "int")
        else None
    )
    too_long_reason = (
        "items must be at most" if "item_max_length" in field else "must be at most"
    )
    too_long_pointer = f"/{name}/0" if "item_max_length" in field else None
    # В query-строке суррогата быть не может: её декодирует сам Flask.
    invalid_text = None if is_query else INVALID_TEXT_VALUES.get(field_type)
    for bad_value, reason, pointer in (
        (wrong, _wrong_value_reason(field, is_query), wrong_pointer),
        (_too_long_value(field), too_long_reason, too_long_pointer),
        (invalid_text, "must be valid Unicode text", None),
        (NUL_TEXT_VALUES.get(field_type), "must be valid Unicode text", None),
    ):
        if bad_value is not None:
            _assert_rejected(
                endpoint,
                method,
                key,
                {**valid, name: bad_value},
                name,
                reason,
                pointer=pointer,
            )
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
            pointer=f"/{name}/1",
        )
    _check_edge_whitespace_rules(endpoint, method, key, valid, field, name)
    min_length = field.get("min_length")
    if isinstance(min_length, int):
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: "x" * (min_length - 1)},
            name,
            f"must be at least {min_length} characters",
        )
    min_value = field.get("min_value")
    if isinstance(min_value, int):
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: min_value - 1},
            name,
            f"must be at least {min_value}",
        )
    max_value = field.get("max_value")
    if isinstance(max_value, int):
        _assert_rejected(
            endpoint,
            method,
            key,
            {**valid, name: max_value + 1},
            name,
            f"must be at most {max_value}",
        )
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
            pointer=f"/{name}/1",
        )
    _check_list_bounds_rules(endpoint, method, key, valid, field, name)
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


_JSON_TYPE_TO_PY = {
    "string": "str",
    "integer": "int",
    "boolean": "bool",
    "object": "dict",
    "array": "list",
}

_OPENAPI_CACHE: dict[str, object] | None = None


def _get_openapi_spec() -> dict[str, object]:
    """Загружает и кеширует OpenAPI-спецификацию с работающего тестового сервера."""
    global _OPENAPI_CACHE
    if _OPENAPI_CACHE is None:
        resp = requests.get(f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S)
        assert_ok(resp, 200)
        data = resp.json()
        assert isinstance(data, dict)
        _OPENAPI_CACHE = data
    return _OPENAPI_CACHE


def _resolve_schema(
    spec: dict[str, object], schema: dict[str, object]
) -> dict[str, object]:
    """Разыменовывает локальную ссылку `$ref` внутри OpenAPI-спецификации."""
    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return schema
    current: object = spec
    for part in ref[2:].split("/"):
        assert isinstance(current, dict)
        current = current[part]
    assert isinstance(current, dict)
    return current


def _match_openapi_path(paths: dict[str, object], endpoint: str) -> dict[str, object]:
    """Находит объект пути OpenAPI для конкретного URL-пути эндпоинта."""
    if endpoint in paths:
        matched = paths[endpoint]
        assert isinstance(matched, dict)
        return matched
    for template, path_item in paths.items():
        if "{" not in template:
            continue
        pattern = "^" + re.sub(r"\{[^}]+\}", r"[^/]+", template) + "$"
        if re.match(pattern, endpoint):
            assert isinstance(path_item, dict)
            return path_item
    raise AssertionError(f"Endpoint {endpoint!r} not found in OpenAPI paths")


def _apply_list_schema_fields(
    spec: dict[str, object],
    field: dict[str, object],
    prop: dict[str, object],
) -> None:
    """Дополняет описание списочного поля `minItems`/`maxItems` и `items.*`."""
    if isinstance(prop.get("minItems"), int):
        field["min_items"] = prop["minItems"]
    if isinstance(prop.get("maxItems"), int):
        field["max_items"] = prop["maxItems"]
    raw_items = prop.get("items")
    if not isinstance(raw_items, dict):
        return
    items = _resolve_schema(spec, raw_items)
    item_json_type = items.get("type")
    if isinstance(item_json_type, str) and item_json_type in _JSON_TYPE_TO_PY:
        field["item_type"] = _JSON_TYPE_TO_PY[item_json_type]
    if item_json_type == "object":
        item_props = items.get("properties")
        if isinstance(item_props, dict):
            item_valid: dict[str, object] = {}
            for sub_name, sub_prop in item_props.items():
                if isinstance(sub_prop, dict):
                    sub_field = _json_schema_to_field(
                        spec,
                        sub_name,
                        _resolve_schema(spec, sub_prop),
                        is_required=True,
                        container="body",
                    )
                    item_valid[sub_name] = _valid_value(sub_field)
            field["item_valid"] = item_valid
    if isinstance(items.get("minimum"), int):
        field["item_min"] = items["minimum"]
    if isinstance(items.get("maxLength"), int):
        field["item_max_length"] = items["maxLength"]
    if items.get("x-not-blank"):
        field["item_not_blank"] = True
    if items.get("x-no-edge-whitespace"):
        field["item_no_edge_whitespace"] = True
    item_pattern = items.get("pattern")
    if isinstance(item_pattern, str):
        field["item_pattern"] = item_pattern
        reason = PATTERN_REASONS.get(item_pattern, "invalid format")
        field["item_pattern_reason"] = (
            reason if reason.startswith("items ") else f"items {reason}"
        )
    item_enum = items.get("enum")
    if isinstance(item_enum, list):
        field["structure"] = [{"name": val} for val in item_enum]


def _json_schema_to_field(
    spec: dict[str, object],
    name: str,
    prop: dict[str, object],
    *,
    is_required: bool,
    container: str,
) -> dict[str, object]:
    """Преобразует JSON Schema поля из OpenAPI в описание для проверок валидации."""
    json_type = str(prop.get("type", "string"))
    py_type = _JSON_TYPE_TO_PY[json_type]
    field: dict[str, object] = {
        "name": name,
        "type": py_type,
        "is_required": is_required,
        "container": container,
    }
    if isinstance(prop.get("minLength"), int):
        field["min_length"] = prop["minLength"]
    if isinstance(prop.get("maxLength"), int):
        field["max_length"] = prop["maxLength"]
    if isinstance(prop.get("minimum"), int):
        field["min_value"] = prop["minimum"]
    if isinstance(prop.get("maximum"), int):
        field["max_value"] = prop["maximum"]
    if prop.get("x-not-blank"):
        field["not_blank"] = True
    if prop.get("x-no-edge-whitespace"):
        field["no_edge_whitespace"] = True
    if isinstance(prop.get("x-max-bytes"), int):
        field["max_bytes"] = prop["x-max-bytes"]
    pattern = prop.get("pattern")
    if isinstance(pattern, str):
        field["pattern"] = pattern
        field["pattern_reason"] = PATTERN_REASONS.get(pattern, "invalid format")
    enum_vals = prop.get("enum")
    if isinstance(enum_vals, list):
        field["allowed"] = enum_vals
    if py_type == "list":
        _apply_list_schema_fields(spec, field, prop)
    return field


def _openapi_operation_fields(endpoint: str, method: str) -> list[dict[str, object]]:
    """Извлекает список описаний входных параметров операции из `GET /openapi.json`."""
    spec = _get_openapi_spec()
    paths = spec["paths"]
    assert isinstance(paths, dict)
    path_item = _match_openapi_path(paths, endpoint)
    operation = path_item[method]
    assert isinstance(operation, dict)

    request_body = operation.get("requestBody")
    if isinstance(request_body, dict):
        content = request_body["content"]
        assert isinstance(content, dict)
        json_media = content["application/json"]
        assert isinstance(json_media, dict)
        raw_schema = json_media["schema"]
        assert isinstance(raw_schema, dict)
        body_schema = _resolve_schema(spec, raw_schema)
        props = body_schema.get("properties")
        raw_required = body_schema.get("required")
        required = set(raw_required) if isinstance(raw_required, list) else set()
        if not isinstance(props, dict):
            return []
        return [
            _json_schema_to_field(
                spec,
                name,
                prop,
                is_required=name in required,
                container="body",
            )
            for name, prop in props.items()
            if isinstance(prop, dict)
        ]

    params = operation.get("parameters")
    if isinstance(params, list):
        fields: list[dict[str, object]] = []
        for param in params:
            if not isinstance(param, dict) or param.get("in") != "query":
                continue
            param_schema = param.get("schema")
            if isinstance(param_schema, dict):
                fields.append(
                    _json_schema_to_field(
                        spec,
                        str(param["name"]),
                        _resolve_schema(spec, param_schema),
                        is_required=bool(param.get("required", False)),
                        container="query",
                    )
                )
        return fields
    return []


def check_endpoint_structure(endpoint: str, method: str) -> None:
    """Читает описание параметров из OpenAPI (`GET /openapi.json`) и проверяет, что
    метод отвергает с понятной причиной неверный тип, нарушение ограничений,
    невалидный Unicode в каждом параметре, неизвестные поля, повторение скалярных
    query-параметров, отсутствие обязательных и тело, не являющееся JSON-объектом.

    Args:
        endpoint: путь запроса.
        method: "get", "post", "put", "patch" или "delete".

    Returns:
        None
    """
    structure = _openapi_operation_fields(endpoint, method)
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
    valid: dict[str, object] = {
        str(field["name"]): _valid_value(field) for field in structure
    }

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
        _check_field_rules(endpoint, method, key, valid, field, is_query)
