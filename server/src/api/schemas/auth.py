"""
Схемы запросов и ответов для аутентификации
(`/auth/login`, `/auth/refresh`, `/auth/logout`).
"""

from __future__ import annotations

from pydantic import Field

from .base import ApiResponseModel, StrictBodyModel


class AuthLoginPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/login."""

    username: str = Field(default="")
    email: str = Field(default="")
    password: str


class AuthRefreshPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/refresh."""

    refresh_token: str


class AuthLogoutPostRequest(StrictBodyModel):
    """Тело запроса POST /auth/logout."""

    refresh_token: str


class AuthTokensResponse(ApiResponseModel):
    """Ответ 200 для POST /auth/login и POST /auth/refresh."""

    access_token: str
    refresh_token: str
