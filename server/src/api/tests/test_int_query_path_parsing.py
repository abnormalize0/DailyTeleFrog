"""
Unit-тесты строгого канонического ASCII-парсинга целых чисел в query-параметрах
(`parse_query_value`, `parse_query`) и path-конвертере `<int:*>` (`_Int32Converter`).
Задача 0152 (`AUD-20261221-0456784-004`).
"""

from __future__ import annotations

import importlib

import pytest
from werkzeug.exceptions import NotFound
from werkzeug.routing import (
    Map,
    Rule,
    ValidationError as RoutingValidationError,
)

from src.api import schemas, shared, validation
from src.api.schemas.base import StrictQueryModel
from src.db.scheme.base import INT32_MAX, INT64_MAX, INT64_MIN

importlib.import_module("src.api.api")

_NON_CANONICAL_INT_VALUES = (
    "1_0",
    "-1_0",
    "0_0",
    " 10 ",
    " 10",
    "10 ",
    "\t10\n",
    "10\n",
    "\r10",
    "+10",
    "+0",
    "-0",
    "-00",
    "-01",
    "00",
    "01",
    "0010",
    "١٠",
    "１０",
    "१०",
    "-١",
    "",
    "-",
    "+",
    "1.0",
    "1e2",
    "abc",
)

_ARTICLES_INT_QUERY_FIELDS = (
    "limit",
    "lower_date",
    "upper_date",
    "lower_rating",
    "upper_rating",
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    (
        ("0", 0),
        ("1", 1),
        ("10", 10),
        ("-1", -1),
        ("-5", -5),
        (str(INT64_MIN), INT64_MIN),
        (str(INT64_MAX), INT64_MAX),
        ("1" + "0" * 310, 10**310),
        ("-" + "1" + "0" * 310, -(10**310)),
    ),
)
def test_parse_query_value_accepts_canonical_ascii_int(raw: str, expected: int) -> None:
    """`parse_query_value(..., 'int')` принимает канонические ASCII целые числа."""
    result = validation.parse_query_value(raw, "int")

    assert type(result) is int
    assert result == expected


@pytest.mark.parametrize("raw", _NON_CANONICAL_INT_VALUES)
def test_parse_query_value_rejects_non_canonical_int(raw: str) -> None:
    """Пробелы, `_`, `+`, ведущие нули, `-0` и не-ASCII цифры не парсятся в `int`."""
    result = validation.parse_query_value(raw, "int")

    assert type(result) is str
    assert result == raw


def test_parse_query_value_handles_int_max_str_digits_limit() -> None:
    """Строка длиннее `int_max_str_digits` (4300) возвращается как `str` без 500."""
    huge = "9" * 5000

    result = validation.parse_query_value(huge, "int")

    assert type(result) is str
    assert result == huge


@pytest.mark.parametrize("field_name", _ARTICLES_INT_QUERY_FIELDS)
@pytest.mark.parametrize(
    "raw_value",
    (
        "1_0",
        " 10 ",
        "\t10\n",
        "10\n",
        "+10",
        "0010",
        "-0",
        "١٠",
        "１０",
    ),
)
def test_parse_query_articles_rejects_non_canonical_int_fields(
    field_name: str, raw_value: str
) -> None:
    """Ленты статей отклоняют неканонические `int`-параметры с 422 `must be int`."""
    with shared.app.test_request_context("/", query_string={field_name: raw_value}):
        parsed, response = shared.parse_query(schemas.ArticlesNewGetQuery)

    assert parsed is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": f"/{field_name}", "detail": "must be int"}]


def test_parse_query_articles_accepts_canonical_zero_negative_and_positive() -> None:
    """Валидные канонические `0`, `-1`, `-5`, `10` проходят `ArticlesNewGetQuery`."""
    with shared.app.test_request_context(
        "/?limit=10&lower_date=-1&upper_date=0&lower_rating=-5&upper_rating=0"
    ):
        parsed, response = shared.parse_query(schemas.ArticlesNewGetQuery)

    assert response is None
    assert parsed is not None
    assert parsed.limit == 10
    assert parsed.lower_date == -1
    assert parsed.upper_date == 0
    assert parsed.lower_rating == -5
    assert parsed.upper_rating == 0


def test_parse_query_list_int_rejects_non_canonical_item_with_index() -> None:
    """Неканонический элемент в `list[int]` query-параметра даёт `422` с индексом."""

    class _IdsQuery(StrictQueryModel):
        ids: list[int]

    with shared.app.test_request_context("/?ids=1&ids=001&ids=1_0"):
        parsed, response = shared.parse_query(_IdsQuery)

    assert parsed is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/ids/1", "detail": "must contain int"},
        {"pointer": "/ids/2", "detail": "must contain int"},
    ]


@pytest.mark.parametrize(
    ("method", "path"),
    (
        ("GET", "/articles/١"),
        ("GET", "/articles/１"),
        ("GET", "/articles/00"),
        ("GET", "/articles/01"),
        ("GET", "/articles/001"),
        ("GET", "/articles/+1"),
        ("GET", "/articles/-1"),
        ("GET", "/articles/-0"),
        ("GET", "/articles/1_0"),
        ("GET", "/articles/ 1"),
        ("GET", "/articles/1\n"),
        ("GET", "/articles/001/data"),
        ("PUT", "/articles/١/like"),
        ("DELETE", "/articles/01/dislike"),
        ("POST", "/articles/001/comments"),
        ("GET", "/comments/١"),
        ("GET", "/comments/001"),
        ("GET", "/comments/01/data"),
        ("PUT", "/comments/01/like"),
        ("DELETE", "/comments/01/like"),
        ("PUT", "/comments/١/dislike"),
    ),
)
def test_url_map_rejects_non_canonical_int_path_segments(
    method: str, path: str
) -> None:
    """`url_map` не матчит не-ASCII цифры, ведущие нули и спецсимволы в `<int:*>`."""
    adapter = shared.app.url_map.bind("localhost")

    with pytest.raises(NotFound):
        adapter.match(path, method=method)


@pytest.mark.parametrize(
    ("method", "path", "expected_endpoint", "expected_values"),
    (
        ("GET", "/articles/0", "api_articles_item_get", {"article_id": 0}),
        ("GET", "/articles/1", "api_articles_item_get", {"article_id": 1}),
        (
            "GET",
            f"/articles/{INT32_MAX}",
            "api_articles_item_get",
            {"article_id": INT32_MAX},
        ),
        ("GET", "/comments/0", "api_comments_item_get", {"comment_id": 0}),
        ("GET", "/comments/1", "api_comments_item_get", {"comment_id": 1}),
        ("PUT", "/comments/1/like", "api_comments_like_put", {"comment_id": 1}),
    ),
)
def test_url_map_matches_canonical_int_path_segments(
    method: str,
    path: str,
    expected_endpoint: str,
    expected_values: dict[str, int],
) -> None:
    """Канонические ASCII path-сегменты (`0`, `1`, `INT32_MAX`) матчатся штатно."""
    adapter = shared.app.url_map.bind("localhost")

    endpoint, values = adapter.match(path, method=method)

    assert endpoint == expected_endpoint
    assert values == expected_values


@pytest.mark.parametrize(
    ("method", "path"),
    (
        ("GET", "/articles/%D9%A1"),
        ("GET", "/articles/001"),
        ("GET", "/comments/001"),
        ("PUT", "/comments/01/like"),
    ),
)
def test_client_returns_404_problem_details_for_non_canonical_int_path(
    method: str, path: str
) -> None:
    """Неканонический `<int:*>` путь даёт 404 Problem Details до входа в хендлер."""
    response = shared.app.test_client().open(path, method=method)

    assert response.status_code == 404
    assert response.content_type == "application/problem+json"
    body = response.get_json()
    assert isinstance(body, dict)
    assert body["type"] == "about:blank"
    assert body["status"] == 404


def test_int32_converter_signed_mode_also_rejects_minus_zero_and_non_canonical() -> (
    None
):
    """При `signed=True` конвертер `_Int32Converter` также запрещает `-0`, `01`, `١`."""
    url_map = Map(
        [Rule("/items/<int(signed=True):num>", endpoint="item")],
        converters={"int": shared._Int32Converter},
    )
    adapter = url_map.bind("localhost")

    assert adapter.match("/items/0") == ("item", {"num": 0})
    assert adapter.match("/items/1") == ("item", {"num": 1})
    assert adapter.match("/items/-1") == ("item", {"num": -1})

    for bad_path in ("/items/-0", "/items/00", "/items/01", "/items/-01", "/items/١"):
        with pytest.raises(NotFound):
            adapter.match(bad_path)

    converter = shared._Int32Converter(url_map)
    assert converter.to_python("0") == 0
    assert converter.to_python("1") == 1
    for bad_raw in ("001", "١", "1_0", "+1", "1\n"):
        with pytest.raises(RoutingValidationError):
            converter.to_python(bad_raw)
