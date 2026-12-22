"""
Unit-тесты правил разбора JSON-входа: итеративная проверка NUL-байтов без
рекурсии, ограничение глубины вложенности JSON и запрет non-finite float
(NaN, Infinity, -Infinity) на входе и при сериализации.
"""

from __future__ import annotations

import pytest

from src.api import shared, text_rules, validation
from src.api.schemas.articles import ArticlesPostRequest
from src.api.schemas.base import StrictBodyModel


class _NestedDictBody(StrictBodyModel):
    payload: dict[str, object]


def _make_nested_dict(depth: int, leaf: object = "ok") -> dict[str, object]:
    """Строит вложенный словарь заданной глубины итеративно (без рекурсии)."""
    current: object = leaf
    for _ in range(depth):
        current = {"a": current}
    assert isinstance(current, dict)
    return current


def test_contains_nul_handles_deep_nesting_without_recursion_error() -> None:
    deep_clean = _make_nested_dict(1500, leaf="ok")
    deep_with_nul = _make_nested_dict(1500, leaf="bad\x00value")

    assert text_rules._contains_nul(deep_clean) is False
    assert text_rules._contains_nul(deep_with_nul) is True


@pytest.mark.parametrize("depth", [100, 500, 1500])
def test_parse_body_rejects_deeply_nested_json_with_422(depth: int) -> None:
    nested = '{"a":' * depth + "1" + "}" * depth
    payload = '{"title":"t","body":[' + nested + '],"preview_text":"ok"}'

    with shared.app.test_request_context(data=payload, content_type="application/json"):
        parsed, response = validation.parse_body(ArticlesPostRequest)

    assert parsed is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"]


def test_parse_body_accepts_json_within_depth_limit() -> None:
    nested = _make_nested_dict(10, leaf="ok")
    with shared.app.test_request_context(json={"payload": nested}):
        parsed_nested, response_nested = validation.parse_body(_NestedDictBody)

    assert response_nested is None
    assert parsed_nested is not None

    article_payload = {
        "title": "valid",
        "body": [{"type": "text", "content": "ok"}],
        "preview_text": "ok",
    }
    with shared.app.test_request_context(json=article_payload):
        parsed, response = validation.parse_body(ArticlesPostRequest)

    assert response is None
    assert parsed is not None
    assert parsed.title == "valid"


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_parse_body_rejects_non_finite_floats(token: str) -> None:
    payload = (
        f'{{"title": "t", "body": [{{"type": "text", "content": {token}}}], '
        f'"preview_text": "ok"}}'
    )

    with shared.app.test_request_context(data=payload, content_type="application/json"):
        parsed, response = validation.parse_body(ArticlesPostRequest)

    assert parsed is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [
        {"pointer": "/body", "detail": "must not contain NaN or Infinity"}
    ]

    dict_payload = f'{{"payload": {{"nested": {token}}}}}'
    with shared.app.test_request_context(
        data=dict_payload, content_type="application/json"
    ):
        parsed_dict, response_dict = validation.parse_body(_NestedDictBody)
    assert parsed_dict is None
    assert response_dict is not None
    assert response_dict.status_code == 422
    assert response_dict.get_json(force=True)["errors"] == [
        {"pointer": "/payload", "detail": "must not contain NaN or Infinity"}
    ]


@pytest.mark.parametrize(
    "bad_value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        {"nested": [1, float("nan")]},
        {"nested": {"inner": float("inf")}},
    ],
)
def test_is_valid_text_rejects_non_finite_floats(bad_value: object) -> None:
    assert text_rules.is_valid_text(bad_value) is False


@pytest.mark.parametrize("bad_float", [float("nan"), float("inf"), float("-inf")])
def test_serialize_valid_json_rejects_non_finite_floats(bad_float: float) -> None:
    assert text_rules.serialize_valid_json({"x": bad_float}) is None


@pytest.mark.parametrize("bad_float", [float("nan"), float("inf"), float("-inf")])
def test_flask_json_provider_rejects_non_finite_floats(bad_float: float) -> None:
    with pytest.raises(ValueError):
        shared.app.json.dumps({"x": bad_float})
