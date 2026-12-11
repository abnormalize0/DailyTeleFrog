"""
Схемы запросов и ответов для комментариев
(`/articles/{id}/comments`, `/comments/{id}`, `/comments/{id}/data`).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import ApiResponseModel, StrictQueryModel
from .common import AuthorPreview, DeletedAuthorPreview

COMMENT_DATA_FIELDS = [
    "likes",
    "dislikes",
    "rating",
    "creation_date",
    "is_liked",
    "is_disliked",
]

CommentDataField = Literal[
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


class CommentItemResponse(ApiResponseModel):
    """Ответ 200 GET /comments/{id} (полный комментарий или структурная заглушка)."""

    id: int
    article_id: int
    parent_id: int
    is_deleted: bool
    author_preview: AuthorPreview | DeletedAuthorPreview | None = None
    text: str | None = None
    creation_date: int | None = None
    likes: int | None = None
    dislikes: int | None = None
    rating: int | None = None
    is_liked: bool | None = None
    is_disliked: bool | None = None


class CommentsDataGetQuery(StrictQueryModel):
    """Query-параметры GET /comments/{id}/data."""

    requested_data: list[CommentDataField] = Field(
        ...,
        max_length=len(COMMENT_DATA_FIELDS),
    )


class CommentDataResponse(ApiResponseModel):
    """Ответ 200 GET /comments/{id}/data (запрошенные поля или is_deleted=True)."""

    is_deleted: bool | None = None
    likes: int | None = None
    dislikes: int | None = None
    rating: int | None = None
    creation_date: int | None = None
    is_liked: bool | None = None
    is_disliked: bool | None = None
