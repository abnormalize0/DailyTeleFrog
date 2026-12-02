"""
Схемы запросов и ответов для комментариев (`/articles/{id}/comments`, `/comments/{id}`).
"""

from __future__ import annotations

from pydantic import Field

from .base import ApiResponseModel, StrictQueryModel, field_meta

COMMENT_DATA_FIELDS = [
    "likes",
    "dislikes",
    "rating",
    "creation_date",
    "is_liked",
    "is_disliked",
]


class CommentCreateResponse(ApiResponseModel):
    """Ответ 201 POST /articles/{id}/comments."""

    id: int


class CommentsItemGetQuery(StrictQueryModel):
    """Query-параметры GET /comments/{id}."""

    requested_data: list[str] = Field(
        ...,
        json_schema_extra=field_meta(
            structure=COMMENT_DATA_FIELDS,
            max_items=len(COMMENT_DATA_FIELDS),
        ),
    )


class CommentDataResponse(ApiResponseModel):
    """Ответ 200 GET /comments/{id} (запрошенные поля или is_deleted=True)."""

    is_deleted: bool | None = None
    likes: int | None = None
    dislikes: int | None = None
    rating: int | None = None
    creation_date: int | None = None
    is_liked: bool | None = None
    is_disliked: bool | None = None
