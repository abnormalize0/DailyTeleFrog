"""
Unit-тесты защитного ограничения `max_length` на входных строковых полях
аутентификации и проверки текущего пароля (см. decisions/0007-input-rules.md).
"""

from __future__ import annotations

import importlib

import pytest
from pydantic import BaseModel, ValidationError

from src.api import openapi, schemas, validation
from src.api.schemas.base import AUTH_FIELD_MAX_LENGTH

importlib.import_module("src.api.api")


def _auth_field_cases() -> list[tuple[type[BaseModel], str, dict[str, object]]]:
    """Возвращает пары (модель, проверяемое поле, валидная база тела запроса)."""
    return [
        (schemas.AuthLoginPostRequest, "username", {"password": "secret"}),
        (schemas.AuthLoginPostRequest, "email", {"password": "secret"}),
        (schemas.AuthLoginPostRequest, "password", {"username": "alice"}),
        (schemas.AuthRefreshPostRequest, "refresh_token", {}),
        (schemas.AuthLogoutPostRequest, "refresh_token", {}),
        (schemas.UsersMeDeleteRequest, "password", {}),
        (schemas.UsersMeEmailPutRequest, "password", {"email": "new@example.com"}),
        (
            schemas.UsersMePasswordPutRequest,
            "previous_password",
            {"new_password": "newpassword123"},
        ),
    ]


@pytest.mark.parametrize(
    ("model_cls", "field_name", "base_payload"),
    _auth_field_cases(),
    ids=lambda item: item.__name__ if isinstance(item, type) else str(item),
)
def test_auth_fields_reject_over_max_length(
    model_cls: type[BaseModel],
    field_name: str,
    base_payload: dict[str, object],
) -> None:
    """Строка длиннее защитного потолка отклоняется на уровне Pydantic-схемы."""
    payload = {**base_payload, field_name: "a" * (AUTH_FIELD_MAX_LENGTH + 1)}

    parsed, errors = validation.validate_model(model_cls, payload)

    assert parsed is None
    assert errors == [
        {
            "pointer": f"/{field_name}",
            "detail": f"must be at most {AUTH_FIELD_MAX_LENGTH} characters",
        }
    ]
    with pytest.raises(ValidationError):
        model_cls.model_validate(payload)


@pytest.mark.parametrize(
    ("model_cls", "field_name", "base_payload"),
    _auth_field_cases(),
    ids=lambda item: item.__name__ if isinstance(item, type) else str(item),
)
def test_auth_fields_accept_boundary_and_arbitrary_format(
    model_cls: type[BaseModel],
    field_name: str,
    base_payload: dict[str, object],
) -> None:
    """Ровно `AUTH_FIELD_MAX_LENGTH` и произвольный формат (без min_length/pattern)
    проходят схему: вход не должен раскрывать политику паролей и ломать старые аккаунты.
    """
    boundary_payload = {**base_payload, field_name: "A" * AUTH_FIELD_MAX_LENGTH}
    parsed, errors = validation.validate_model(model_cls, boundary_payload)
    assert errors == []
    assert parsed is not None

    short_payload = {**base_payload, field_name: "X"}
    parsed_short, errors_short = validation.validate_model(model_cls, short_payload)
    assert errors_short == []
    assert parsed_short is not None


def test_openapi_exposes_auth_fields_max_length_without_format_rules() -> None:
    """В OpenAPI у всех auth/password-полей задан `maxLength`, но нет
    `minLength` и `pattern`.
    """
    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    expected_fields = [
        ("AuthLoginPostRequest", "username"),
        ("AuthLoginPostRequest", "email"),
        ("AuthLoginPostRequest", "password"),
        ("AuthRefreshPostRequest", "refresh_token"),
        ("AuthLogoutPostRequest", "refresh_token"),
        ("UsersMeDeleteRequest", "password"),
        ("UsersMeEmailPutRequest", "password"),
        ("UsersMePasswordPutRequest", "previous_password"),
    ]
    for schema_name, field_name in expected_fields:
        prop = oa_schemas[schema_name]["properties"][field_name]
        assert prop.get("maxLength") == AUTH_FIELD_MAX_LENGTH, (schema_name, field_name)
        assert "minLength" not in prop, (schema_name, field_name)
        assert "pattern" not in prop, (schema_name, field_name)
