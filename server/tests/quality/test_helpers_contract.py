"""
Компактные unit-тесты контрактного хелпера `tests/helpers.py`: перенос
`x-no-edge-whitespace` из OpenAPI 3.1, генерация сценариев JSON Pointer с
индексом элемента списка и строгая сверка `assert_error(..., errors=...)`.
"""

from __future__ import annotations

import importlib
import json

import pytest
import requests

from src.api import openapi
from tests import helpers

importlib.import_module("src.api.api")


def _extract_fields(
    spec: dict[str, object], endpoint: str, method: str
) -> dict[str, dict[str, object]]:
    paths = spec["paths"]
    assert isinstance(paths, dict)
    operation = helpers._match_openapi_path(paths, endpoint)[method]
    assert isinstance(operation, dict)

    result: dict[str, dict[str, object]] = {}
    request_body = operation.get("requestBody")
    if isinstance(request_body, dict):
        content = request_body["content"]
        assert isinstance(content, dict)
        raw_schema = content["application/json"]["schema"]
        body_schema = helpers._resolve_schema(spec, raw_schema)
        props = body_schema.get("properties")
        raw_req = body_schema.get("required")
        required = set(raw_req) if isinstance(raw_req, list) else set()
        assert isinstance(props, dict)
        for name, prop in props.items():
            assert isinstance(prop, dict)
            result[name] = helpers._json_schema_to_field(
                spec, name, prop, is_required=name in required, container="body"
            )
        return result

    for param in operation.get("parameters") or []:
        if not isinstance(param, dict) or param.get("in") != "query":
            continue
        param_schema = param.get("schema")
        assert isinstance(param_schema, dict)
        name = str(param["name"])
        result[name] = helpers._json_schema_to_field(
            spec,
            name,
            helpers._resolve_schema(spec, param_schema),
            is_required=bool(param.get("required", False)),
            container="query",
        )
    return result


def test_helpers_extract_and_build_edge_whitespace_scenarios_from_openapi() -> None:
    """`tests/helpers.py` переносит `x-no-edge-whitespace` строго туда, где оно
    объявлено в OpenAPI, и генерирует сценарии с точным JSON Pointer.
    """
    spec = openapi.build_openapi_spec()

    for ep in ("/tags/subscription", "/tags/blacklist"):
        for method in ("put", "delete"):
            tag_field = _extract_fields(spec, ep, method)["tag"]
            assert tag_field.get("no_edge_whitespace") is True
            assert helpers._edge_whitespace_scenarios(tag_field)[0][0][1] == "/tag"

    post_fields = _extract_fields(spec, "/articles", "post")
    assert post_fields["tags"].get("item_no_edge_whitespace") is True
    assert helpers._edge_whitespace_scenarios(post_fields["tags"])[0][0][1] == "/tags/1"
    assert helpers._edge_whitespace_scenarios(post_fields["title"]) == ([], [])

    for feed_ep in ("/articles/popular", "/articles/new", "/articles/personal"):
        fields = _extract_fields(spec, feed_ep, "get")
        for tag_filter in ("include_tags", "exclude_tags"):
            assert fields[tag_filter].get("item_no_edge_whitespace") is True
            assert (
                helpers._edge_whitespace_scenarios(fields[tag_filter])[0][0][1]
                == f"/{tag_filter}/1"
            )
        assert helpers._edge_whitespace_scenarios(fields["cursor"]) == ([], [])

    user_fields = _extract_fields(spec, "/users", "post")
    assert user_fields["nickname"].get("no_edge_whitespace") is True
    assert helpers._edge_whitespace_scenarios(user_fields["username"]) == ([], [])


def test_assert_error_checks_exact_validation_errors_and_rejects_non_validation() -> (
    None
):
    """`assert_error(..., errors=...)` требует точного совпадения и отклоняет
    аргумент `errors` для не-validation ошибок.
    """

    def _resp(code: int, payload: dict[str, object]) -> requests.Response:
        r = requests.Response()
        r.status_code = code
        r.headers["Content-Type"] = "application/problem+json"
        r._content = json.dumps(payload).encode("utf-8")
        return r

    val_resp = _resp(
        422,
        {
            "type": "/errors/validation",
            "title": "Validation Error",
            "status": 422,
            "detail": "Wrong request parameters structure",
            "errors": [{"pointer": "/limit", "detail": "must be at least 1"}],
        },
    )
    helpers.assert_error(
        val_resp,
        "validation",
        "Wrong request parameters structure",
        errors=[{"pointer": "/limit", "detail": "must be at least 1"}],
    )
    with pytest.raises(AssertionError):
        helpers.assert_error(
            val_resp,
            "validation",
            "Wrong request parameters structure",
            errors=[{"pointer": "/limit", "detail": "wrong"}],
        )

    nf_resp = _resp(
        404,
        {
            "type": "/errors/not-found",
            "title": "Not Found",
            "status": 404,
            "detail": "Cannot find article with id: 1",
        },
    )
    with pytest.raises(ValueError, match="validation"):
        helpers.assert_error(
            nf_resp,
            "not-found",
            "Cannot find article with id: 1",
            errors=[{"pointer": "/id", "detail": "not found"}],
        )
