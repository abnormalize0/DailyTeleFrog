"""
Unit-тесты правил валидации `nickname`, `ErrorType.TooManyRequests` (`Retry-After`)
и контракта OpenAPI 3.1 для `POST /users`, `GET /users/me` и `PATCH /users/me`
(`REQ-USR-001`, `REQ-USR-002`, `REQ-USR-003`, `REQ-USR-011`, `REQ-SYS-003`,
`REQ-SYS-009`, `AC-04`, `AC-05`, `AC-06`, `AC-08`).
"""

from __future__ import annotations

import json
from typing import cast

import pytest

from src.api import errors, openapi, schemas, validation
from src.request_status import ErrorType, Status, StatusType


@pytest.mark.parametrize(
    "bad_nickname",
    [
        " Frog",
        "Frog ",
        " Frog ",
        "\u00a0Frog",
        "Frog\u200b",
        "\u3164Frog",
        "Frog\u3000",
    ],
)
def test_nickname_rejects_edge_whitespace_in_post_and_patch(
    bad_nickname: str,
) -> None:
    """REQ-USR-001 / REQ-USR-003 / REQ-SYS-009 / AC-06: ведущие и хвостовые
    пробельные или невидимые символы в `nickname` отклоняются с 422.
    """
    _, post_errors = validation.validate_model(
        schemas.UsersPostRequest,
        {
            "username": "valid_user",
            "nickname": bad_nickname,
            "email": "valid@test.test",
            "password": "password123",
        },
    )
    assert post_errors == [
        {
            "pointer": "/nickname",
            "detail": "must not have leading or trailing whitespace",
        }
    ]

    _, patch_errors = validation.validate_model(
        schemas.UsersMePatchRequest,
        {"nickname": bad_nickname},
    )
    assert patch_errors == [
        {
            "pointer": "/nickname",
            "detail": "must not have leading or trailing whitespace",
        }
    ]


@pytest.mark.parametrize("good_nickname", ["Frog", "Жаба 🐸", "two words", "Ёж"])
def test_nickname_accepts_internal_spaces_in_post_and_patch(
    good_nickname: str,
) -> None:
    """REQ-USR-001 / REQ-USR-003 / AC-06: внутренние пробелы и Unicode допустимы."""
    parsed_post, post_errors = validation.validate_model(
        schemas.UsersPostRequest,
        {
            "username": "valid_user",
            "nickname": good_nickname,
            "email": "valid@test.test",
            "password": "password123",
        },
    )
    assert post_errors == []
    assert parsed_post is not None
    assert parsed_post.nickname == good_nickname

    parsed_patch, patch_errors = validation.validate_model(
        schemas.UsersMePatchRequest,
        {"nickname": good_nickname},
    )
    assert patch_errors == []
    assert parsed_patch is not None
    assert parsed_patch.nickname == good_nickname


def test_status_retry_after_invariants_and_problem_response() -> None:
    """REQ-SYS-003 / AC-04 / AC-08: `Status.retry_after` валидируется строго для
    `TooManyRequests` (`int >= 1`) и пробрасывается в HTTP-заголовок `Retry-After`.
    """
    status_with_header = Status.error(
        ErrorType.TooManyRequests,
        "Nickname can only be changed once every 7 days",
        retry_after=3600,
    )
    assert status_with_header.retry_after == 3600
    response = errors.problem_response(status_with_header)
    assert response.status_code == 429
    assert response.mimetype == "application/problem+json"
    assert response.headers.get("Retry-After") == "3600"
    assert json.loads(response.get_data(as_text=True)) == {
        "type": "/errors/too-many-requests",
        "title": "Too many requests",
        "status": 429,
        "detail": "Nickname can only be changed once every 7 days",
    }

    # Для общего TooManyRequests заголовок Retry-After опционален.
    status_no_header = Status.error(ErrorType.TooManyRequests, "Slow down")
    assert status_no_header.retry_after is None
    resp_no_header = errors.problem_response(status_no_header)
    assert resp_no_header.status_code == 429
    assert "Retry-After" not in resp_no_header.headers

    # Негативные проверки инвариантов retry_after.
    with pytest.raises(ValueError, match="OK status"):
        Status(StatusType.OK, retry_after=10)
    with pytest.raises(ValueError, match="TooManyRequests"):
        Status.error(ErrorType.Conflict, "Conflict", retry_after=10)
    for bad_type in (True, False, "10", 1.5):
        with pytest.raises(TypeError, match="retry_after must be an int"):
            Status.error(
                ErrorType.TooManyRequests,
                "Slow down",
                retry_after=cast(int, bad_type),
            )
    for non_positive in (0, -1, -100):
        with pytest.raises(ValueError, match="retry_after must be >= 1"):
            Status.error(
                ErrorType.TooManyRequests, "Slow down", retry_after=non_positive
            )


def test_openapi_spec_declares_nickname_contract_and_429() -> None:
    """REQ-USR-001 / REQ-USR-002 / REQ-USR-003 / REQ-SYS-003 / AC-08: контракт
    `x-no-edge-whitespace`, `nickname_change_available_at`, `409` и `429` с
    заголовком `Retry-After` отражён в OpenAPI.
    """
    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    for schema_name in ("UsersPostRequest", "UsersMePatchRequest"):
        schema_obj = oa_schemas[schema_name]
        assert isinstance(schema_obj, dict)
        props = schema_obj["properties"]
        assert isinstance(props, dict)
        nick_prop = props["nickname"]
        assert isinstance(nick_prop, dict)
        assert nick_prop.get("x-no-edge-whitespace") is True

    user_me_resp = oa_schemas["UserMeDataResponse"]
    assert isinstance(user_me_resp, dict)
    resp_props = user_me_resp["properties"]
    assert isinstance(resp_props, dict)
    avail_prop = resp_props["nickname_change_available_at"]
    assert isinstance(avail_prop, dict)
    assert avail_prop.get("anyOf") == [{"type": "integer"}, {"type": "null"}]

    paths = spec["paths"]
    assert isinstance(paths, dict)
    users_me_path = paths["/users/me"]
    assert isinstance(users_me_path, dict)
    patch_op = users_me_path["patch"]
    assert isinstance(patch_op, dict)
    patch_responses = patch_op["responses"]
    assert isinstance(patch_responses, dict)
    assert "409" in patch_responses
    assert "429" in patch_responses
    resp_429 = patch_responses["429"]
    assert isinstance(resp_429, dict)
    headers_429 = resp_429["headers"]
    assert isinstance(headers_429, dict)
    assert headers_429["Retry-After"] == {
        "description": "Seconds until the action can be retried",
        "schema": {"type": "integer", "minimum": 1},
    }
