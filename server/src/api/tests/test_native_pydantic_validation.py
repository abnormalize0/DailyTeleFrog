"""
Unit-тесты нативной валидации Pydantic v2: проверка, что прямой `model_validate`
применяет все доменные ограничения схем, что `validation.py` поддерживает
вложенные Pydantic-модели, `Enum` и `Literal`, и что OpenAPI не содержит
legacy-ключей `OPTIONS`.
"""

from __future__ import annotations

from enum import Enum
import importlib
from typing import Literal

import pytest
from pydantic import Field, ValidationError

from src.api import openapi, schemas, shared, validation
from src.api.schemas.articles import ARTICLE_TAGS_MAX_ITEMS
from src.api.schemas.base import (
    ARTICLE_BLOCK_CONTENT_MAX_LENGTH,
    ARTICLE_BODY_MAX_BLOCKS,
    ARTICLE_PREVIEW_TEXT_MAX_LENGTH,
    StrictBodyModel,
    StrictQueryModel,
)

importlib.import_module("src.api.api")


class _SampleStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


class _NestedBlock(StrictBodyModel):
    kind: Literal["paragraph", "image"]
    text: str = Field(..., min_length=1)


class _CompositeRequest(StrictBodyModel):
    status: _SampleStatus
    mode: Literal["fast", "safe"]
    block: _NestedBlock
    blocks: list[_NestedBlock] = Field(default_factory=list)


class _EnumQuery(StrictQueryModel):
    status: _SampleStatus = _SampleStatus.DRAFT
    mode: Literal["fast", "safe"] = "fast"


def test_direct_model_validate_enforces_all_schema_rules() -> None:
    """Прямой `model_validate` применяет not_blank, pattern, лимиты блоков и списки."""
    valid_body = [{"type": "text", "content": "Текст статьи"}]
    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {"title": "   ", "body": valid_body, "preview_text": "Анонс"}
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {"title": "bad\x01title", "body": valid_body, "preview_text": "Анонс"}
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {"title": "ok", "body": [], "preview_text": "Анонс"}
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {
                "title": "ok",
                "body": valid_body,
                "preview_text": "x" * (ARTICLE_PREVIEW_TEXT_MAX_LENGTH + 1),
            }
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {
                "title": "ok",
                "body": valid_body,
                "preview_text": "Анонс",
                "tags": ["good", "   "],
            }
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesPostRequest.model_validate(
            {
                "title": "ok",
                "body": valid_body,
                "preview_text": "Анонс",
                "tags": ["t"] * (ARTICLE_TAGS_MAX_ITEMS + 1),
            }
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesGetQuery.model_validate(
            {"limit": 0, "sort_column": "creation_date"}
        )

    with pytest.raises(ValidationError):
        schemas.ArticlesGetQuery.model_validate({"limit": 10, "sort_column": "bogus"})

    with pytest.raises(ValidationError):
        schemas.UsersPostRequest.model_validate(
            {
                "username": "BAD_USER",
                "nickname": "Nick",
                "email": "user@example.com",
                "password": "password123",
            }
        )


def test_validate_model_supports_nested_models_enum_and_literal() -> None:
    """`validate_model` поддерживает вложенные Pydantic-модели, Enum и Literal."""
    valid_payload: dict[str, object] = {
        "status": "published",
        "mode": "safe",
        "block": {"kind": "paragraph", "text": "hello"},
        "blocks": [{"kind": "image", "text": "cover.png"}],
    }
    parsed, errors = validation.validate_model(_CompositeRequest, valid_payload)
    assert errors == []
    assert parsed is not None
    assert parsed.status is _SampleStatus.PUBLISHED
    assert parsed.mode == "safe"
    assert parsed.block.kind == "paragraph"
    assert len(parsed.blocks) == 1

    bad_payload: dict[str, object] = {
        "status": "archived",
        "mode": "turbo",
        "block": {"kind": "video", "text": ""},
        "blocks": [
            {"kind": "paragraph", "text": "ok"},
            {"kind": "image", "text": ""},
        ],
    }
    bad_parsed, bad_errors = validation.validate_model(_CompositeRequest, bad_payload)
    assert bad_parsed is None
    pointers = {item["pointer"]: item["detail"] for item in bad_errors}
    assert "/status" in pointers
    assert "/mode" in pointers
    assert "/block/kind" in pointers
    assert "/block/text" in pointers
    assert "/blocks/1/text" in pointers


def test_parse_query_supports_enum_and_literal() -> None:
    """`parse_query` поддерживает Enum и Literal в query-параметрах."""
    with shared.app.test_request_context("/demo?status=published&mode=safe"):
        parsed, err = validation.parse_query(_EnumQuery)
    assert err is None
    assert parsed is not None
    assert parsed.status is _SampleStatus.PUBLISHED
    assert parsed.mode == "safe"

    with shared.app.test_request_context("/demo?status=unknown&mode=turbo"):
        bad_parsed, bad_err = validation.parse_query(_EnumQuery)
    assert bad_parsed is None
    assert bad_err is not None
    assert bad_err.status_code == 422
    details = {item["pointer"]: item["detail"] for item in bad_err.get_json()["errors"]}
    assert "/status" in details
    assert "/mode" in details


def test_openapi_has_no_legacy_options_keys() -> None:
    """В OpenAPI нет legacy-ключей `OPTIONS`, есть JSON Schema и `x-*`."""
    # Проверяем регистрацию базовых field_validator-хуков входных моделей.
    decorators = StrictBodyModel.__pydantic_decorators__.field_validators
    assert "_validate_input_invariants" in decorators
    assert "_validate_plain_dict_unicode" in decorators
    assert callable(StrictBodyModel._validate_input_invariants)
    assert callable(StrictBodyModel._validate_plain_dict_unicode)
    spec = openapi.build_openapi_spec()
    legacy_keys = {
        "allowed",
        "structure",
        "item_type",
        "item_min",
        "item_max_length",
        "item_not_blank",
        "item_pattern",
        "item_pattern_reason",
        "pattern_reason",
        "max_items",
        "max_bytes",
        "not_blank",
    }

    def _walk(node: object, path: str = "") -> list[str]:
        found: list[str] = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key in legacy_keys:
                    found.append(f"{path}.{key}")
                found.extend(_walk(value, f"{path}.{key}"))
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                found.extend(_walk(item, f"{path}[{idx}]"))
        return found

    assert _walk(spec) == []

    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)
    articles_post = oa_schemas["ArticlesPostRequest"]["properties"]
    assert articles_post["title"].get("x-not-blank") is True
    assert articles_post["body"].get("minItems") == 1
    assert articles_post["body"].get("maxItems") == ARTICLE_BODY_MAX_BLOCKS
    assert articles_post["preview_text"].get("x-not-blank") is True
    assert articles_post["preview_text"].get("maxLength") == (
        ARTICLE_PREVIEW_TEXT_MAX_LENGTH
    )
    article_block = oa_schemas["ArticleBlock"]["properties"]
    assert article_block["content"].get("x-not-blank") is True
    assert article_block["content"].get("maxLength") == ARTICLE_BLOCK_CONTENT_MAX_LENGTH
    assert articles_post["tags"].get("maxItems") == ARTICLE_TAGS_MAX_ITEMS
    assert articles_post["tags"]["items"].get("x-not-blank") is True


def test_auth_login_request_enforces_username_email_xor() -> None:
    """`AuthLoginPostRequest.model_validate` отклоняет оба ключа и пустой логин."""
    both_cases: tuple[dict[str, object], ...] = (
        {"username": "frog", "email": "", "password": "secret"},
        {"username": "", "email": "frog@test.test", "password": "secret"},
        {"username": "", "email": "", "password": "secret"},
        {"username": "frog", "email": "frog@test.test", "password": "secret"},
    )
    expected_both = [
        {"pointer": "/username", "detail": "cannot be used together with email"},
        {"pointer": "/email", "detail": "cannot be used together with username"},
    ]
    for payload in both_cases:
        with pytest.raises(ValidationError):
            schemas.AuthLoginPostRequest.model_validate(payload)
        parsed, errors = validation.validate_model(
            schemas.AuthLoginPostRequest, payload
        )
        assert parsed is None
        assert errors == expected_both

    missing_cases: tuple[dict[str, object], ...] = (
        {"password": "secret"},
        {"username": "", "password": "secret"},
        {"email": "", "password": "secret"},
    )
    expected_missing = [
        {"pointer": "/username", "detail": "username or email is required"},
        {"pointer": "/email", "detail": "username or email is required"},
    ]
    for payload in missing_cases:
        with pytest.raises(ValidationError):
            schemas.AuthLoginPostRequest.model_validate(payload)
        parsed, errors = validation.validate_model(
            schemas.AuthLoginPostRequest, payload
        )
        assert parsed is None
        assert errors == expected_missing

    by_username = schemas.AuthLoginPostRequest.model_validate(
        {"username": "frog", "password": "secret"}
    )
    assert by_username.username == "frog"
    assert by_username.email == ""

    by_email = schemas.AuthLoginPostRequest.model_validate(
        {"email": "frog@test.test", "password": "secret"}
    )
    assert by_email.username == ""
    assert by_email.email == "frog@test.test"
