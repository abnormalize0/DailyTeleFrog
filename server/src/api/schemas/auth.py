"""
Схемы запросов и ответов для аутентификации
(`/auth/login`, `/auth/refresh`, `/auth/logout`).
"""

from __future__ import annotations

from pydantic import Field

from .base import AUTH_FIELD_MAX_LENGTH, ApiResponseModel, StrictBodyModel


class AuthLoginPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/login."""

    # Формат и min_length на входе не проверяются (см. decisions/0007-input-rules.md),
    # но единый защитный потолок отсекает многомегабайтные строки до PBKDF2 и MySQL.
    username: str = Field(default="", max_length=AUTH_FIELD_MAX_LENGTH)
    email: str = Field(default="", max_length=AUTH_FIELD_MAX_LENGTH)
    password: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)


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
