"""
Схемы запросов и ответов для аутентификации
(`/auth/login`, `/auth/refresh`, `/auth/logout`).
"""

from __future__ import annotations

from pydantic import Field, GetJsonSchemaHandler, ValidationError, model_validator
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, InitErrorDetails

from .base import AUTH_FIELD_MAX_LENGTH, ApiResponseModel, StrictBodyModel

_BOTH_IDENTIFIERS_ERRORS: list[dict[str, str]] = [
    {"pointer": "/username", "detail": "cannot be used together with email"},
    {"pointer": "/email", "detail": "cannot be used together with username"},
]
_MISSING_IDENTIFIER_ERRORS: list[dict[str, str]] = [
    {"pointer": "/username", "detail": "username or email is required"},
    {"pointer": "/email", "detail": "username or email is required"},
]


class AuthLoginPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/login."""

    # Формат и min_length на входе не проверяются (см. decisions/0007-input-rules.md),
    # но единый защитный потолок отсекает многомегабайтные строки до PBKDF2 и MySQL.
    username: str = Field(default="", max_length=AUTH_FIELD_MAX_LENGTH)
    email: str = Field(default="", max_length=AUTH_FIELD_MAX_LENGTH)
    password: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)

    @model_validator(mode="after")
    def _validate_login_identifier(self) -> AuthLoginPostRequest:
        """Проверяет взаимоисключение `username` и `email`: ровно один идентификатор."""
        if "username" in self.model_fields_set and "email" in self.model_fields_set:
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                [
                    InitErrorDetails(
                        type="value_error",
                        loc=("username",),
                        input=self.username,
                        ctx={
                            "error": ValueError(_BOTH_IDENTIFIERS_ERRORS[0]["detail"])
                        },
                    ),
                    InitErrorDetails(
                        type="value_error",
                        loc=("email",),
                        input=self.email,
                        ctx={
                            "error": ValueError(_BOTH_IDENTIFIERS_ERRORS[1]["detail"])
                        },
                    ),
                ],
            )
        if not self.username and not self.email:
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                [
                    InitErrorDetails(
                        type="value_error",
                        loc=("username",),
                        input=self.username,
                        ctx={
                            "error": ValueError(_MISSING_IDENTIFIER_ERRORS[0]["detail"])
                        },
                    ),
                    InitErrorDetails(
                        type="value_error",
                        loc=("email",),
                        input=self.email,
                        ctx={
                            "error": ValueError(_MISSING_IDENTIFIER_ERRORS[1]["detail"])
                        },
                    ),
                ],
            )
        return self

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        """Отражает в JSON Schema/OpenAPI требование ровно одного непустого
        идентификатора (`username` или `email`) и убирает ложный `default: ""`.
        """
        json_schema = handler(core_schema)
        json_schema = handler.resolve_ref_schema(json_schema)
        props = json_schema.get("properties")
        if isinstance(props, dict):
            for field_name in ("username", "email"):
                prop = props.get(field_name)
                if isinstance(prop, dict):
                    prop.pop("default", None)
        # Выражаем XOR-правило из `_validate_login_identifier`: требуется ровно
        # один ключ (`username` или `email`) ненулевой длины, причём наличие
        # второго ключа запрещено даже с пустым значением.
        json_schema["oneOf"] = [
            {
                "required": ["username"],
                "properties": {"username": {"minLength": 1}},
                "not": {"required": ["email"]},
            },
            {
                "required": ["email"],
                "properties": {"email": {"minLength": 1}},
                "not": {"required": ["username"]},
            },
        ]
        return json_schema

    @classmethod
    def validation_detail(cls, errors: list[dict[str, str]]) -> str | None:
        """Сохраняет доменный `detail` 422 для кросс-полевой проверки логина."""
        if errors == _BOTH_IDENTIFIERS_ERRORS:
            return "User cannot log in with both username and email"
        if errors == _MISSING_IDENTIFIER_ERRORS:
            return "User must log in with username or email"
        return None


class AuthRefreshPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/refresh."""

    refresh_token: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)


class AuthLogoutPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/logout."""

    refresh_token: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)


class AuthTokensResponse(ApiResponseModel):
    """Ответ 200 для POST /auth/login и POST /auth/refresh."""

    access_token: str
    refresh_token: str
