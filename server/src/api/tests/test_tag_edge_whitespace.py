"""
Unit-тесты запрета ведущих и хвостовых пробельных/невидимых символов в тегах
(`POST /articles`, `/tags/subscription`, `/tags/blacklist`, `GET /articles`)
и отражения правила в OpenAPI-схеме.
"""

from __future__ import annotations

import importlib

import pytest

from src.api import openapi, schemas, validation
from src.api.schemas.base import TAG_MAX_LENGTH

importlib.import_module("src.api.api")

EDGE_WHITESPACE_TAGS = (
    " RPG",
    "RPG ",
    " RPG ",
    "\u00a0RPG",
    "RPG\u00a0",
    "RPG\u200b",
    "\u200bRPG",
    "\u3164RPG",
    "RPG\u3000",
)

VALID_TAGS = (
    "RPG",
    "Action RPG",
    "Grand  Strategy",
    "C",
    "C/C++",
    "б" * TAG_MAX_LENGTH,
)


@pytest.mark.parametrize("bad_tag", EDGE_WHITESPACE_TAGS)
def test_articles_post_rejects_edge_whitespace_tags(bad_tag: str) -> None:
    """POST /articles отклоняет теги с крайними пробельными/невидимыми символами."""
    parsed, errors = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Valid Title",
            "body": [{"type": "text", "content": "Текст"}],
            "preview_text": "Анонс",
            "tags": ["RPG", bad_tag],
        },
    )
    assert parsed is None
    assert errors == [
        {
            "pointer": "/tags/1",
            "detail": "items must not have leading or trailing whitespace",
        }
    ]


@pytest.mark.parametrize("bad_tag", EDGE_WHITESPACE_TAGS)
def test_tags_relation_query_rejects_edge_whitespace_tag(bad_tag: str) -> None:
    """PUT/DELETE /tags/subscription и /tags/blacklist отклоняют крайние пробелы."""
    parsed, errors = validation.validate_model(
        schemas.TagsRelationQuery,
        {"tag": bad_tag},
    )
    assert parsed is None
    assert errors == [
        {
            "pointer": "/tag",
            "detail": "must not have leading or trailing whitespace",
        }
    ]


@pytest.mark.parametrize("field_name", ("include_tags", "exclude_tags"))
@pytest.mark.parametrize("bad_tag", EDGE_WHITESPACE_TAGS)
def test_articles_get_filters_reject_edge_whitespace_tags(
    field_name: str, bad_tag: str
) -> None:
    """Ленты статей отклоняют крайние пробельные/невидимые символы в фильтрах тегов."""
    for schema_cls in (
        schemas.ArticlesPopularGetQuery,
        schemas.ArticlesNewGetQuery,
        schemas.ArticlesPersonalGetQuery,
    ):
        parsed, errors = validation.validate_model(
            schema_cls,
            {field_name: ["RPG", bad_tag]},
        )
        assert parsed is None
        assert errors == [
            {
                "pointer": f"/{field_name}/1",
                "detail": "items must not have leading or trailing whitespace",
            }
        ]


@pytest.mark.parametrize("valid_tag", VALID_TAGS)
def test_valid_tags_with_inner_spaces_and_symbols_allowed(valid_tag: str) -> None:
    """Теги с внутренними пробелами, спецсимволами и длиной 1..64 разрешены."""
    post_parsed, post_errors = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Valid Title",
            "body": [{"type": "text", "content": "Текст"}],
            "preview_text": "Анонс",
            "tags": [valid_tag],
        },
    )
    assert post_errors == []
    assert post_parsed is not None
    assert post_parsed.tags == [valid_tag]

    rel_parsed, rel_errors = validation.validate_model(
        schemas.TagsRelationQuery,
        {"tag": valid_tag},
    )
    assert rel_errors == []
    assert rel_parsed is not None
    assert rel_parsed.tag == valid_tag

    for schema_cls in (
        schemas.ArticlesPopularGetQuery,
        schemas.ArticlesNewGetQuery,
        schemas.ArticlesPersonalGetQuery,
    ):
        get_parsed, get_errors = validation.validate_model(
            schema_cls,
            {"include_tags": [valid_tag], "exclude_tags": [valid_tag]},
        )
        assert get_errors == []
        assert get_parsed is not None
        assert get_parsed.include_tags == [valid_tag]
        assert get_parsed.exclude_tags == [valid_tag]


def test_tag_validation_error_precedence() -> None:
    """Сохраняется приоритет ошибок: max_length, not_blank и control characters."""
    # Слишком длинный тег с крайним пробелом даёт ошибку длины.
    _, errors = validation.validate_model(
        schemas.TagsRelationQuery, {"tag": " " + "a" * TAG_MAX_LENGTH}
    )
    assert errors == [
        {"pointer": "/tag", "detail": f"must be at most {TAG_MAX_LENGTH} characters"}
    ]

    # Полностью пустая/невидимая строка даёт not_blank, а не edge whitespace.
    for blank_tag in ("   ", "\u200b", "\u3164"):
        _, errors = validation.validate_model(
            schemas.TagsRelationQuery, {"tag": blank_tag}
        )
        assert errors == [{"pointer": "/tag", "detail": "must not be blank"}]

    # Управляющий символ по краю даёт control characters (NO_CONTROL_CHARS_PATTERN).
    for ctrl_tag in ("RPG\n", "\tRPG"):
        _, errors = validation.validate_model(
            schemas.TagsRelationQuery, {"tag": ctrl_tag}
        )
        assert errors == [
            {"pointer": "/tag", "detail": "must not contain control characters"}
        ]


def _schema_props(schemas_dict: dict[str, object], name: str) -> dict[str, object]:
    """Возвращает словарь `properties` схемы OpenAPI с проверкой типов."""
    model_schema = schemas_dict[name]
    assert isinstance(model_schema, dict)
    props = model_schema["properties"]
    assert isinstance(props, dict)
    return props


def _prop_items(props: dict[str, object], field_name: str) -> dict[str, object]:
    """Возвращает словарь `items` списочного поля схемы OpenAPI."""
    field_schema = props[field_name]
    assert isinstance(field_schema, dict)
    items = field_schema["items"]
    assert isinstance(items, dict)
    return items


def _query_param_schemas(
    spec: dict[str, object], path: str, method: str
) -> dict[str, object]:
    """Возвращает словарь `{имя: schema}` для инлайненных query-параметров операции."""
    paths = spec["paths"]
    assert isinstance(paths, dict)
    path_item = paths[path]
    assert isinstance(path_item, dict)
    operation = path_item[method]
    assert isinstance(operation, dict)
    params = operation["parameters"]
    assert isinstance(params, list)
    result: dict[str, object] = {}
    for param in params:
        assert isinstance(param, dict)
        if param.get("in") == "query":
            result[str(param["name"])] = param["schema"]
    return result


def test_openapi_marks_tag_fields_with_no_edge_whitespace() -> None:
    """OpenAPI отражает правило x-no-edge-whitespace для всех полей тегов."""
    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    schemas_dict = components["schemas"]
    assert isinstance(schemas_dict, dict)

    articles_post = _schema_props(schemas_dict, "ArticlesPostRequest")
    assert _prop_items(articles_post, "tags").get("x-no-edge-whitespace") is True

    tags_rel = _query_param_schemas(spec, "/tags/subscription", "put")
    tag_prop = tags_rel["tag"]
    assert isinstance(tag_prop, dict)
    assert tag_prop.get("x-no-edge-whitespace") is True

    for feed_path in ("/articles/popular", "/articles/new", "/articles/personal"):
        feed_params = _query_param_schemas(spec, feed_path, "get")
        assert (
            _prop_items(feed_params, "include_tags").get("x-no-edge-whitespace") is True
        )
        assert (
            _prop_items(feed_params, "exclude_tags").get("x-no-edge-whitespace") is True
        )
