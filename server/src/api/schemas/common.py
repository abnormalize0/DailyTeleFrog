"""
Общие схемы ответов и ошибок (RFC 9457 Problem Details, превью автора).
"""

from __future__ import annotations

from pydantic import ConfigDict, Field, JsonValue

from .base import ApiResponseModel


class ValidationErrorItem(ApiResponseModel):
    """Элемент списка `errors` в ответе 422 `/errors/validation`."""

    pointer: str = Field(..., description="JSON Pointer на поле или пустая строка.")
    detail: str = Field(..., description="Человекочитаемое описание ошибки поля.")


class ProblemDetails(ApiResponseModel):
    """Стандартный ответ об ошибке в формате RFC 9457 (`application/problem+json`)."""

    type: str = Field(..., description="Относительный URI вида ошибки.")
    title: str = Field(..., description="Краткое название вида ошибки.")
    status: int = Field(..., description="HTTP-код статуса ответа.")
    detail: str = Field(..., description="Понятное описание причины ошибки.")


class ValidationProblemDetails(ProblemDetails):
    """Ответ 422 `/errors/validation` с массивом ошибок по полям."""

    errors: list[ValidationErrorItem] = Field(
        ..., description="Список ошибок валидации по полям."
    )


class AuthorPreview(ApiResponseModel):
    """Публичное превью активного автора статьи."""

    avatar: str | None
    nickname: str
    description: str | None
    username: str
    is_deleted: bool


class DeletedAuthorPreview(ApiResponseModel):
    """Заглушка превью для удалённого аккаунта автора."""

    is_deleted: bool


class OpenApiSpecResponse(ApiResponseModel):
    """Ответ 200 GET /openapi.json со спецификацией OpenAPI 3.1.0."""

    model_config = ConfigDict(extra="allow")

    openapi: str
    info: dict[str, JsonValue]
    paths: dict[str, JsonValue]
    components: dict[str, JsonValue]
