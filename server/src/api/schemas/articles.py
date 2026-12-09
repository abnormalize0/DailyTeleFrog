"""
Схемы запросов и ответов для ресурсов статей и комментариев к статьям
(`/articles`, `/articles/{id}`, `/articles/{id}/data`, `/articles/{id}/comments`).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BeforeValidator, Field

from .base import (
    ARTICLE_BODY_MAX_BYTES,
    ARTICLE_TITLE_MAX_LENGTH,
    NO_CONTROL_CHARS_PATTERN,
    TEXT_MAX_BYTES,
    ApiResponseModel,
    JsonObject,
    StrictBodyModel,
    StrictQueryModel,
    TagFilterItem,
    TagItem,
    make_json_object_validator,
    make_max_bytes_validator,
    make_not_blank_validator,
)
from .common import AuthorPreview, DeletedAuthorPreview

ARTICLE_DATA_FIELDS = [
    "likes",
    "dislikes",
    "rating",
    "comments_count",
    "creation_date",
    "tags",
    "is_liked",
    "is_disliked",
]

ArticleDataField = Literal[
    "likes",
    "dislikes",
    "rating",
    "comments_count",
    "creation_date",
    "tags",
    "is_liked",
    "is_disliked",
]

# Максимальное число тегов у одной статьи при создании. Согласовано с
# ARTICLE_FILTER_MAX_ITEMS в GET /articles и ограничивает число вставок
# в article_tags за один запрос.
ARTICLE_TAGS_MAX_ITEMS = 30


class ArticlesPostRequest(StrictBodyModel):
    """Тело запроса POST /articles."""

    title: Annotated[
        str,
        BeforeValidator(make_not_blank_validator(max_length=ARTICLE_TITLE_MAX_LENGTH)),
    ] = Field(
        ...,
        max_length=ARTICLE_TITLE_MAX_LENGTH,
        pattern=NO_CONTROL_CHARS_PATTERN,
        json_schema_extra={"x-not-blank": True},
    )
    body: Annotated[
        JsonObject,
        make_json_object_validator(not_blank=True, max_bytes=ARTICLE_BODY_MAX_BYTES),
    ] = Field(
        ...,
        json_schema_extra={
            "x-not-blank": True,
            "x-max-bytes": ARTICLE_BODY_MAX_BYTES,
        },
    )
    preview: Annotated[
        JsonObject,
        make_json_object_validator(max_bytes=TEXT_MAX_BYTES),
    ] = Field(
        ...,
        json_schema_extra={"x-max-bytes": TEXT_MAX_BYTES},
    )
    tags: list[TagItem] = Field(
        default_factory=list,
        max_length=ARTICLE_TAGS_MAX_ITEMS,
    )


class ArticleCreateResponse(ApiResponseModel):
    """Ответ 201 POST /articles."""

    article_id: int


# Ограничение на число элементов в списочных фильтрах ленты GET /articles.
# В MySQL 8 действует жёсткий лимит в 61 таблицу на join-блок (ER_TOO_MANY_TABLES,
# код 1116), а каждый уникальный тег в include_tags добавляет отдельный
# коррелированный EXISTS по article_tags
# (см. src/db/article_feed.py::apply_include_filters).
# Лимит 30 гарантированно укладывается в ограничение даже вместе с остальными
# фильтрами, подписками и расчётом рейтинга.
ARTICLE_FILTER_MAX_ITEMS = 30


class ArticlesGetQuery(StrictQueryModel):
    """Query-параметры GET /articles."""

    indexes: list[Annotated[int, Field(ge=0)]] = Field(..., max_length=10)
    include_nonsub: bool = Field(default=True)
    sort_column: Literal["creation_date", "rating"] = Field(default="creation_date")
    sort_direction: Literal["descending", "ascending"] = Field(default="descending")
    upper_date: int | None = Field(default=None)
    lower_date: int | None = Field(default=None)
    upper_rating: int | None = Field(default=None)
    lower_rating: int | None = Field(default=None)
    include_tags: list[TagFilterItem] = Field(
        default_factory=list,
        max_length=ARTICLE_FILTER_MAX_ITEMS,
    )
    exclude_tags: list[TagFilterItem] = Field(
        default_factory=list,
        max_length=ARTICLE_FILTER_MAX_ITEMS,
    )
    include_authors: list[str] = Field(
        default_factory=list,
        max_length=ARTICLE_FILTER_MAX_ITEMS,
    )
    exclude_authors: list[str] = Field(
        default_factory=list,
        max_length=ARTICLE_FILTER_MAX_ITEMS,
    )


class ArticlePreviewResponse(ApiResponseModel):
    """Элемент ленты статей в GET /articles."""

    id: int
    title: str
    creation_date: int
    author_preview: AuthorPreview | DeletedAuthorPreview
    preview_content: JsonObject
    likes: int
    dislikes: int
    rating: int
    comments_count: int
    tags: list[str]
    is_liked: bool
    is_disliked: bool


class ArticlesPagesResponse(ApiResponseModel):
    """Ответ 200 GET /articles."""

    pages: dict[str, list[ArticlePreviewResponse]]


class CommentTreeNodeResponse(ApiResponseModel):
    """Узел дерева комментариев в GET /articles/{id}."""

    id: int
    parent_id: int
    is_deleted: bool
    answers: list[CommentTreeNodeResponse]
    author_username: str | None = None
    text: str | None = None
    creation_date: int | None = None
    likes: int | None = None
    dislikes: int | None = None
    rating: int | None = None
    is_liked: bool | None = None
    is_disliked: bool | None = None


class ArticleFullPayload(ApiResponseModel):
    """Полные данные статьи в GET /articles/{id}."""

    creation_date: int
    title: str
    body: JsonObject
    author_preview: AuthorPreview | DeletedAuthorPreview
    preview: JsonObject
    likes: int
    dislikes: int
    rating: int
    comments_count: int
    comments: list[CommentTreeNodeResponse]
    is_liked: bool
    is_disliked: bool
    tags: list[str]


class ArticleItemResponse(ApiResponseModel):
    """Ответ 200 GET /articles/{id}."""

    article: ArticleFullPayload


class ArticlesDataGetQuery(StrictQueryModel):
    """Query-параметры GET /articles/{id}/data."""

    requested_data: list[ArticleDataField] = Field(
        ...,
        max_length=len(ARTICLE_DATA_FIELDS),
    )


class ArticleDataResponse(ApiResponseModel):
    """Ответ 200 GET /articles/{id}/data (присутствуют только запрошенные поля)."""

    likes: int | None = None
    dislikes: int | None = None
    rating: int | None = None
    comments_count: int | None = None
    creation_date: int | None = None
    tags: list[str] | None = None
    is_liked: bool | None = None
    is_disliked: bool | None = None


class ArticlesCommentsPostRequest(StrictBodyModel):
    """Тело запроса POST /articles/{id}/comments."""

    text: Annotated[
        str,
        BeforeValidator(make_not_blank_validator()),
        AfterValidator(make_max_bytes_validator(TEXT_MAX_BYTES)),
    ] = Field(
        ...,
        json_schema_extra={"x-not-blank": True, "x-max-bytes": TEXT_MAX_BYTES},
    )
    parent: int
