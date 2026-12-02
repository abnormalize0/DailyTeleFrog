"""
Unit-тесты правил разбора JSON-входа: итеративная проверка NUL-байтов без
рекурсии, ограничение глубины вложенности JSON и запрет non-finite float
(NaN, Infinity, -Infinity) на входе и при сериализации.
"""

from __future__ import annotations

import pytest

from src.api import shared, text_rules, validation
from src.api.schemas.articles import ArticlesPostRequest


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
    payload = '{"title":"t","body":' + nested + ',"preview":{"p":1}}'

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
    payload = {"title": "valid", "body": nested, "preview": {"p": 1}}

    with shared.app.test_request_context(json=payload):
        parsed, response = validation.parse_body(ArticlesPostRequest)

    assert response is None
    assert parsed is not None
    assert parsed.title == "valid"


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("field", ["body", "preview"])
def test_parse_body_rejects_non_finite_floats(field: str, token: str) -> None:
    body_json = f'{{"nested": [{token}]}}' if field == "body" else '{"ok": 1}'
    preview_json = f'{{"nested": {token}}}' if field == "preview" else '{"ok": 1}'
    payload = f'{{"title": "t", "body": {body_json}, "preview": {preview_json}}}'

    with shared.app.test_request_context(data=payload, content_type="application/json"):
        parsed, response = validation.parse_body(ArticlesPostRequest)

    assert parsed is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [
        {"pointer": f"/{field}", "detail": "must not contain NaN or Infinity"}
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
def test_stored_size_rejects_non_finite_floats(bad_float: float) -> None:
    with pytest.raises(ValueError):
        text_rules.stored_size({"x": bad_float})


@pytest.mark.parametrize("bad_float", [float("nan"), float("inf"), float("-inf")])
def test_flask_json_provider_rejects_non_finite_floats(bad_float: float) -> None:
    with pytest.raises(ValueError):
        shared.app.json.dumps({"x": bad_float})
