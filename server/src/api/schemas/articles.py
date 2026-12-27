"""
Схемы запросов и ответов для ресурсов статей, лент и комментариев к статьям
(`/articles`, `/articles/popular`, `/articles/new`, `/articles/personal`,
`/articles/{id}`, `/articles/{id}/data`, `/articles/{id}/comments`).
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal, get_args

from pydantic import (
    BeforeValidator,
    Field,
    PrivateAttr,
    ValidationError,
    model_validator,
)
from pydantic_core import InitErrorDetails

from ...db.article import SerializedJson
from ...db.article_feed import (
    POPULAR_DEFAULT_PERIOD,
    FeedCursor,
    PopularPeriod,
    decode_cursor,
)
from ...db.comment import DEFAULT_COMMENT_SORT, CommentSort
from ...db.scheme.base import INT32_MAX, INT64_MAX, INT64_MIN
from .base import (
    ARTICLE_BLOCK_CONTENT_MAX_LENGTH,
    ARTICLE_BODY_MAX_BLOCKS,
    ARTICLE_PREVIEW_IMAGE_MAX_LENGTH,
    ARTICLE_PREVIEW_TEXT_MAX_LENGTH,
    ARTICLE_TITLE_MAX_LENGTH,
    COMMENT_TEXT_MAX_LENGTH,
    NO_CONTROL_CHARS_PATTERN,
    NO_CONTROL_CHARS_REASON,
    OPTIONAL_URL_PATTERN,
    URL_PATTERN,
    URL_PATTERN_REASON,
    ApiResponseModel,
    StrictBodyModel,
    StrictQueryModel,
    TagFilterItem,
    TagItem,
    _StrictInputModel,
    _ValidationInfo,
    make_not_blank_validator,
)
from .common import AuthorPreview, DeletedAuthorPreview

ArticleBlockType = Literal["text", "heading", "rating", "video", "image"]

_NO_CONTROL_CHARS_RE = re.compile(NO_CONTROL_CHARS_PATTERN)
_URL_RE = re.compile(URL_PATTERN)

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

ARTICLE_DATA_FIELDS: tuple[str, ...] = get_args(ArticleDataField)

# Максимальное число тегов у одной статьи при создании. Согласовано с
# ARTICLE_FILTER_MAX_ITEMS в лентах статей и ограничивает число вставок
# в article_tags за один запрос.
ARTICLE_TAGS_MAX_ITEMS = 30


class ArticleBlock(_StrictInputModel):
    """Входной структурированный блок тела статьи (см. decisions/0032)."""

    type: ArticleBlockType
    content: Annotated[
        str,
        BeforeValidator(
            make_not_blank_validator(max_length=ARTICLE_BLOCK_CONTENT_MAX_LENGTH)
        ),
    ] = Field(
        ...,
        max_length=ARTICLE_BLOCK_CONTENT_MAX_LENGTH,
        json_schema_extra={"x-not-blank": True},
    )

    @model_validator(mode="after")
    def _validate_content_by_type(self) -> ArticleBlock:
        """Проверяет формат `content` в зависимости от типа блока.

        Используется `fullmatch`, а не `match`: в Python `re` якорь `$` при
        `match` совпадает перед завершающим `\\n`, тогда как Rust `regex` в
        Pydantic `Field(pattern=...)` и `fullmatch` отклоняют хвост `\\n`.
        """
        if self.type == "heading" and not _NO_CONTROL_CHARS_RE.fullmatch(self.content):
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                [
                    InitErrorDetails(
                        type="value_error",
                        loc=("content",),
                        input=self.content,
                        ctx={"error": ValueError(NO_CONTROL_CHARS_REASON)},
                    )
                ],
            )
        if self.type in ("video", "image") and not _URL_RE.fullmatch(self.content):
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                [
                    InitErrorDetails(
                        type="value_error",
                        loc=("content",),
                        input=self.content,
                        ctx={"error": ValueError(URL_PATTERN_REASON)},
                    )
                ],
            )
        return self


class ArticleBlockResponse(ApiResponseModel):
    """Структурированный блок тела статьи в ответе `GET /articles/{id}`."""

    type: ArticleBlockType
    content: str


class ArticlePreviewPayload(ApiResponseModel):
    """Собранное сервером превью статьи (`article_preview`)."""

    text: str
    image: str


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
    body: list[ArticleBlock] = Field(
        ...,
        min_length=1,
        max_length=ARTICLE_BODY_MAX_BLOCKS,
    )
    preview_text: Annotated[
        str,
        BeforeValidator(
            make_not_blank_validator(
                max_length=ARTICLE_PREVIEW_TEXT_MAX_LENGTH,
                allow_empty=True,
            )
        ),
    ] = Field(
        default="",
        max_length=ARTICLE_PREVIEW_TEXT_MAX_LENGTH,
        json_schema_extra={"x-not-blank": True},
    )
    preview_image: str = Field(
        default="",
        max_length=ARTICLE_PREVIEW_IMAGE_MAX_LENGTH,
        pattern=OPTIONAL_URL_PATTERN,
    )
    tags: list[TagItem] = Field(
        default_factory=list,
        max_length=ARTICLE_TAGS_MAX_ITEMS,
    )

    @model_validator(mode="after")
    def _validate_preview_and_serialize(
        self, info: _ValidationInfo
    ) -> ArticlesPostRequest:
        """Требует непустой `preview_text` или `preview_image` и однократно
        сериализует `body` и `article_preview` для записи в БД.
        """
        if not self.preview_text and not self.preview_image:
            raise ValidationError.from_exception_data(
                self.__class__.__name__,
                [
                    InitErrorDetails(
                        type="value_error",
                        loc=("preview_text",),
                        input=self.preview_text,
                        ctx={
                            "error": ValueError(
                                "either preview_text or preview_image must be provided"
                            )
                        },
                    )
                ],
            )
        if isinstance(info.context, dict):
            bucket = info.context.get("serialized_json")
            if isinstance(bucket, dict):
                body_dicts = [block.model_dump(mode="python") for block in self.body]
                bucket["body"] = SerializedJson(
                    json.dumps(body_dicts, ensure_ascii=False, allow_nan=False)
                )
                preview_dict = {
                    "text": self.preview_text,
                    "image": self.preview_image,
                }
                bucket["article_preview"] = SerializedJson(
                    json.dumps(preview_dict, ensure_ascii=False, allow_nan=False)
                )
        return self


class ArticleCreateResponse(ApiResponseModel):
    """Ответ 201 POST /articles."""

    article_id: int


# Ограничение на число элементов в списочных фильтрах лент статей.
# В MySQL 8 действует жёсткий лимит в 61 таблицу на join-блок (ER_TOO_MANY_TABLES,
# код 1116), а каждый уникальный тег в include_tags добавляет отдельный
# коррелированный EXISTS по article_tags
# (см. src/db/article_feed.py::apply_include_filters).
# Лимит 30 гарантированно укладывается в ограничение даже вместе с остальными
# фильтрами, подписками и расчётом рейтинга.
ARTICLE_FILTER_MAX_ITEMS = 30


# Параметры keyset/cursor-пагинации лент статей (см. decisions/0035).
ARTICLES_DEFAULT_LIMIT = 20
ARTICLES_MAX_LIMIT = 50
ARTICLES_CURSOR_MAX_LENGTH = 256


class _ArticlesFeedBaseQuery(StrictQueryModel):
    """Общие query-параметры пагинации и фильтрации для всех трёх лент статей."""

    limit: int = Field(
        default=ARTICLES_DEFAULT_LIMIT,
        ge=1,
        le=ARTICLES_MAX_LIMIT,
    )
    cursor: str | None = Field(
        default=None,
        max_length=ARTICLES_CURSOR_MAX_LENGTH,
    )
    upper_rating: int | None = Field(default=None, ge=INT64_MIN, le=INT64_MAX)
    lower_rating: int | None = Field(default=None, ge=INT64_MIN, le=INT64_MAX)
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

    _parsed_cursor: FeedCursor | None = PrivateAttr(default=None)

    def _collect_rating_bounds_errors(self) -> list[InitErrorDetails]:
        """Проверяет согласованность диапазона рейтинга."""
        if (
            self.lower_rating is not None
            and self.upper_rating is not None
            and self.lower_rating > self.upper_rating
        ):
            return [
                InitErrorDetails(
                    type="value_error",
                    loc=("lower_rating",),
                    input=self.lower_rating,
                    ctx={
                        "error": ValueError(
                            "must be less than or equal to upper_rating"
                        )
                    },
                )
            ]
        return []

    def parsed_cursor(self) -> FeedCursor | None:
        """Возвращает уже провалидированный `FeedCursor` или `None`."""
        return self._parsed_cursor


class ArticlesPopularGetQuery(_ArticlesFeedBaseQuery):
    """Query-параметры GET /articles/popular."""

    period: PopularPeriod = Field(default=POPULAR_DEFAULT_PERIOD)

    @model_validator(mode="after")
    def _validate_popular_params(self) -> ArticlesPopularGetQuery:
        """Проверяет границы рейтинга и декодирует курсор ленты «Популярная»."""
        line_errors = self._collect_rating_bounds_errors()
        if self.cursor is not None:
            try:
                self._parsed_cursor = decode_cursor(self.cursor, "popular", self.period)
            except ValueError as exc:
                line_errors.append(
                    InitErrorDetails(
                        type="value_error",
                        loc=("cursor",),
                        input=self.cursor,
                        ctx={"error": exc},
                    )
                )
        if line_errors:
            raise ValidationError.from_exception_data(
                self.__class__.__name__, line_errors
            )
        return self


class _ArticlesChronoFeedQuery(_ArticlesFeedBaseQuery):
    """Общие query-параметры хронологических лент (`GET /articles/new`,
    `GET /articles/personal`), дополняющие базу диапазоном дат публикации.
    """

    upper_date: int | None = Field(default=None, ge=INT64_MIN, le=INT64_MAX)
    lower_date: int | None = Field(default=None, ge=INT64_MIN, le=INT64_MAX)

    def _collect_chrono_bounds_errors(self) -> list[InitErrorDetails]:
        """Проверяет согласованность диапазонов дат и рейтинга."""
        line_errors: list[InitErrorDetails] = []
        if (
            self.lower_date is not None
            and self.upper_date is not None
            and self.lower_date > self.upper_date
        ):
            line_errors.append(
                InitErrorDetails(
                    type="value_error",
                    loc=("lower_date",),
                    input=self.lower_date,
                    ctx={
                        "error": ValueError("must be less than or equal to upper_date")
                    },
                )
            )
        line_errors.extend(self._collect_rating_bounds_errors())
        return line_errors


class ArticlesNewGetQuery(_ArticlesChronoFeedQuery):
    """Query-параметры GET /articles/new."""

    @model_validator(mode="after")
    def _validate_new_params(self) -> ArticlesNewGetQuery:
        """Проверяет границы дат/рейтинга и декодирует курсор ленты «Новая»."""
        line_errors = self._collect_chrono_bounds_errors()
        if self.cursor is not None:
            try:
                self._parsed_cursor = decode_cursor(self.cursor, "new")
            except ValueError as exc:
                line_errors.append(
                    InitErrorDetails(
                        type="value_error",
                        loc=("cursor",),
                        input=self.cursor,
                        ctx={"error": exc},
                    )
                )
        if line_errors:
            raise ValidationError.from_exception_data(
                self.__class__.__name__, line_errors
            )
        return self


class ArticlesPersonalGetQuery(_ArticlesChronoFeedQuery):
    """Query-параметры GET /articles/personal."""

    @model_validator(mode="after")
    def _validate_personal_params(self) -> ArticlesPersonalGetQuery:
        """Проверяет границы дат/рейтинга и декодирует курсор «Своей ленты»."""
        line_errors = self._collect_chrono_bounds_errors()
        if self.cursor is not None:
            try:
                self._parsed_cursor = decode_cursor(self.cursor, "personal")
            except ValueError as exc:
                line_errors.append(
                    InitErrorDetails(
                        type="value_error",
                        loc=("cursor",),
                        input=self.cursor,
                        ctx={"error": exc},
                    )
                )
        if line_errors:
            raise ValidationError.from_exception_data(
                self.__class__.__name__, line_errors
            )
        return self


class ArticlePreviewResponse(ApiResponseModel):
    """Элемент ленты статей в /articles/popular, /articles/new, /articles/personal."""

    id: int
    title: str
    creation_date: int
    author_preview: AuthorPreview | DeletedAuthorPreview
    article_preview: ArticlePreviewPayload
    likes: int
    dislikes: int
    rating: int
    comments_count: int
    tags: list[str]
    is_liked: bool
    is_disliked: bool


class ArticlesFeedResponse(ApiResponseModel):
    """Ответ 200 лент статей (см. decisions/0035)."""

    articles: list[ArticlePreviewResponse]
    next_cursor: str | None
    has_more: bool


class CommentTreeNodeResponse(ApiResponseModel):
    """Узел дерева комментариев в GET /articles/{id}."""

    id: int
    parent_id: int
    is_deleted: bool
    answers: list[CommentTreeNodeResponse]
    author_preview: AuthorPreview | DeletedAuthorPreview | None = None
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
    body: list[ArticleBlockResponse]
    author_preview: AuthorPreview | DeletedAuthorPreview
    article_preview: ArticlePreviewPayload
    likes: int
    dislikes: int
    rating: int
    comments_count: int
    comments: list[CommentTreeNodeResponse]
    is_liked: bool
    is_disliked: bool
    tags: list[str]


class ArticlesItemGetQuery(StrictQueryModel):
    """Query-параметры GET /articles/{id}."""

    comments_sort: CommentSort = Field(default=DEFAULT_COMMENT_SORT)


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
        BeforeValidator(make_not_blank_validator(max_length=COMMENT_TEXT_MAX_LENGTH)),
    ] = Field(
        ...,
        max_length=COMMENT_TEXT_MAX_LENGTH,
        json_schema_extra={"x-not-blank": True},
    )
    # -1 обозначает комментарий верхнего уровня (в БД хранится как NULL),
    # положительные значения — id родительского комментария (32-bit INT).
    parent: int = Field(..., ge=-1, le=INT32_MAX)
