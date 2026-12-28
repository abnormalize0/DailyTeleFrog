"""
Pydantic-схемы ответа для healthcheck-эндпоинта `GET /health`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import ApiResponseModel


class HealthResponse(ApiResponseModel):
    """Ответ 200 GET /health о готовности приложения и подключения к БД."""

    status: Literal["ok"] = Field(
        default="ok", description="Состояние сервиса и подключения к БД."
    )
