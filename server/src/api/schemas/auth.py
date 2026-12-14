"""
Схемы запросов и ответов для аутентификации
(`/auth/login`, `/auth/refresh`, `/auth/logout`).
"""

from __future__ import annotations

from pydantic import Field, ValidationError, model_validator
from pydantic_core import InitErrorDetails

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
