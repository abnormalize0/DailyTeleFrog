"""
Unit-тесты контрактного хелпера `tests/helpers.py` для `x-no-edge-whitespace`
и JSON Pointer с индексом элемента плоского списка (`/<field>/<index>`).
"""

from __future__ import annotations

import importlib
import json

import pytest
import requests

from src.api import openapi, schemas, validation
from tests import helpers

importlib.import_module("src.api.api")


def _extract_fields_from_spec(
    spec: dict[str, object], endpoint: str, method: str
) -> dict[str, dict[str, object]]:
    """Извлекает описания параметров операции через функции `tests/helpers.py`."""
    paths = spec["paths"]
    assert isinstance(paths, dict)
    path_item = helpers._match_openapi_path(paths, endpoint)
    operation = path_item[method]
    assert isinstance(operation, dict)

    result: dict[str, dict[str, object]] = {}
    request_body = operation.get("requestBody")
    if isinstance(request_body, dict):
        content = request_body["content"]
        assert isinstance(content, dict)
        json_media = content["application/json"]
        assert isinstance(json_media, dict)
        raw_schema = json_media["schema"]
        assert isinstance(raw_schema, dict)
        body_schema = helpers._resolve_schema(spec, raw_schema)
        props = body_schema.get("properties")
        raw_required = body_schema.get("required")
        required = set(raw_required) if isinstance(raw_required, list) else set()
        assert isinstance(props, dict)
        for name, prop in props.items():
            assert isinstance(prop, dict)
            result[name] = helpers._json_schema_to_field(
                spec, name, prop, is_required=name in required, container="body"
            )
        return result

    params = operation.get("parameters")
    if isinstance(params, list):
        for param in params:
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


def test_helpers_extract_no_edge_whitespace_only_where_declared() -> None:
    """Хелпер переносит x-no-edge-whitespace только для полей с расширением."""
    spec = openapi.build_openapi_spec()

    # Одиночный тег (query-параметр tag).
    for endpoint in ("/tags/subscription", "/tags/blacklist"):
        for method in ("put", "delete"):
            fields = _extract_fields_from_spec(spec, endpoint, method)
            assert fields["tag"].get("no_edge_whitespace") is True
            assert "item_no_edge_whitespace" not in fields["tag"]

    # Публикация статьи: tags — список с расширением, title — обычная строка без него.
    post_fields = _extract_fields_from_spec(spec, "/articles", "post")
    assert post_fields["tags"].get("item_no_edge_whitespace") is True
    assert "no_edge_whitespace" not in post_fields["tags"]
    assert "no_edge_whitespace" not in post_fields["title"]
    assert "item_no_edge_whitespace" not in post_fields["title"]

    # Фильтры лент: include_tags/exclude_tags — списки с расширением,
    # include_authors/exclude_authors — списки строк без расширения.
    for feed_path in ("/articles/popular", "/articles/new", "/articles/personal"):
        get_fields = _extract_fields_from_spec(spec, feed_path, "get")
        for tag_filter in ("include_tags", "exclude_tags"):
            assert get_fields[tag_filter].get("item_no_edge_whitespace") is True
            assert "no_edge_whitespace" not in get_fields[tag_filter]
        for other_field in ("include_authors", "exclude_authors", "cursor"):
            assert "no_edge_whitespace" not in get_fields[other_field]
            assert "item_no_edge_whitespace" not in get_fields[other_field]

    # nickname в POST /users объявляет x-no-edge-whitespace (ADR 0034),
    # остальные строковые поля — без этого расширения.
    user_fields = _extract_fields_from_spec(spec, "/users", "post")
    assert user_fields["nickname"].get("no_edge_whitespace") is True
    for field_name in ("username", "email", "description"):
        assert "no_edge_whitespace" not in user_fields[field_name]


def test_helpers_build_exact_edge_whitespace_scenarios_from_openapi() -> None:
    """Сверяет точный перечень сценариев `x-no-edge-whitespace`, которые запускает
    хелпер для полей с расширением и без него.
    """
    spec = openapi.build_openapi_spec()

    for endpoint in ("/tags/subscription", "/tags/blacklist"):
        for method in ("put", "delete"):
            tag_field = _extract_fields_from_spec(spec, endpoint, method)["tag"]
            assert helpers._edge_whitespace_scenarios(tag_field) == (
                [
                    (" tag", "/tag", "must not have leading or trailing whitespace"),
                    ("tag ", "/tag", "must not have leading or trailing whitespace"),
                ],
                ["tag name"],
            )

    post_fields = _extract_fields_from_spec(spec, "/articles", "post")
    assert helpers._edge_whitespace_scenarios(post_fields["tags"]) == (
        [
            (
                ["tag", " tag"],
                "/tags/1",
                "items must not have leading or trailing whitespace",
            ),
            (
                ["tag", "tag "],
                "/tags/1",
                "items must not have leading or trailing whitespace",
            ),
        ],
        [["tag", "tag name"]],
    )
    assert helpers._edge_whitespace_scenarios(post_fields["title"]) == ([], [])

    for feed_path in ("/articles/popular", "/articles/new", "/articles/personal"):
        get_fields = _extract_fields_from_spec(spec, feed_path, "get")
        for field_name in ("include_tags", "exclude_tags"):
            assert helpers._edge_whitespace_scenarios(get_fields[field_name]) == (
                [
                    (
                        ["tag", " tag"],
                        f"/{field_name}/1",
                        "items must not have leading or trailing whitespace",
                    ),
                    (
                        ["tag", "tag "],
                        f"/{field_name}/1",
                        "items must not have leading or trailing whitespace",
                    ),
                ],
                [["tag", "tag name"]],
            )
        for other_field in ("include_authors", "exclude_authors", "cursor"):
            assert helpers._edge_whitespace_scenarios(get_fields[other_field]) == (
                [],
                [],
            )

    user_fields = _extract_fields_from_spec(spec, "/users", "post")
    assert helpers._edge_whitespace_scenarios(user_fields["nickname"]) == (
        [
            (" tag", "/nickname", "must not have leading or trailing whitespace"),
            ("tag ", "/nickname", "must not have leading or trailing whitespace"),
        ],
        ["tag name"],
    )
    for field_name in ("username", "email", "description"):
        assert helpers._edge_whitespace_scenarios(user_fields[field_name]) == ([], [])


@pytest.mark.parametrize("bad_tag", (" RPG", "RPG "))
def test_list_item_edge_whitespace_pointer_includes_second_element_index(
    bad_tag: str,
) -> None:
    """Ошибка во втором элементе списка тегов возвращает pointer с индексом /1."""
    parsed_post, post_errors = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Valid Title",
            "body": [{"type": "text", "content": "Текст"}],
            "preview_text": "Анонс",
            "tags": ["RPG", bad_tag],
        },
    )
    assert parsed_post is None
    assert post_errors == [
        {
            "pointer": "/tags/1",
            "detail": "items must not have leading or trailing whitespace",
        }
    ]

    for schema_cls in (
        schemas.ArticlesPopularGetQuery,
        schemas.ArticlesNewGetQuery,
        schemas.ArticlesPersonalGetQuery,
    ):
        for field_name in ("include_tags", "exclude_tags"):
            parsed_get, get_errors = validation.validate_model(
                schema_cls,
                {field_name: ["RPG", bad_tag]},
            )
            assert parsed_get is None
            assert get_errors == [
                {
                    "pointer": f"/{field_name}/1",
                    "detail": "items must not have leading or trailing whitespace",
                }
            ]


def test_inner_space_allowed_and_plain_string_allows_edge_spaces() -> None:
    """Внутренний пробел допустим в тегах; обычные строки без расширения не
    ограничены.
    """
    parsed_post, post_errors = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": " Title with edge spaces ",
            "body": [{"type": "text", "content": "Текст"}],
            "preview_text": "Анонс",
            "tags": ["RPG", "Action RPG"],
        },
    )
    assert post_errors == []
    assert parsed_post is not None
    assert parsed_post.tags == ["RPG", "Action RPG"]
    assert parsed_post.title == " Title with edge spaces "

    parsed_rel, rel_errors = validation.validate_model(
        schemas.TagsRelationQuery,
        {"tag": "Action RPG"},
    )
    assert rel_errors == []
    assert parsed_rel is not None
    assert parsed_rel.tag == "Action RPG"


def _make_problem_response(
    status_code: int, payload: dict[str, object]
) -> requests.Response:
    """Создаёт объект `requests.Response` с телом Problem Details для unit-тестов."""
    response = requests.Response()
    response.status_code = status_code
    response.headers["Content-Type"] = "application/problem+json"
    response._content = json.dumps(payload).encode("utf-8")
    return response


def test_assert_error_checks_exact_validation_errors() -> None:
    """`assert_error(..., errors=...)` принимает точный список и роняет при
    расхождении.
    """
    response = _make_problem_response(
        422,
        {
            "type": "/errors/validation",
            "title": "Validation Error",
            "status": 422,
            "detail": "Wrong request parameters structure",
            "errors": [
                {"pointer": "/limit", "detail": "must be at least 1"},
            ],
        },
    )

    helpers.assert_error(
        response,
        "validation",
        "Wrong request parameters structure",
        errors=[{"pointer": "/limit", "detail": "must be at least 1"}],
    )

    with pytest.raises(AssertionError):
        helpers.assert_error(
            response,
            "validation",
            "Wrong request parameters structure",
            errors=[{"pointer": "/limit", "detail": "different detail"}],
        )

    with pytest.raises(AssertionError):
        helpers.assert_error(
            response,
            "validation",
            "Wrong request parameters structure",
            errors=[
                {"pointer": "/limit", "detail": "must be at least 1"},
                {"pointer": "/cursor", "detail": "invalid cursor"},
            ],
        )


def test_assert_error_rejects_errors_arg_for_non_validation_error() -> None:
    """Передача `errors` для не-validation ошибки сразу даёт ValueError."""
    response = _make_problem_response(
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
            response,
            "not-found",
            "Cannot find article with id: 1",
            errors=[{"pointer": "/id", "detail": "not found"}],
        )
