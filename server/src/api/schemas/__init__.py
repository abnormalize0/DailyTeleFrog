"""
Пакет типизированных Pydantic v2 схем запросов и ответов REST API.
"""

from pydantic import JsonValue

from .articles import (
    ArticleCreateResponse,
    ArticleDataResponse,
    ArticleFullPayload,
    ArticleItemResponse,
    ArticlePreviewResponse,
    ArticlesCommentsPostRequest,
    ArticlesDataGetQuery,
    ArticlesFeedResponse,
    ArticlesGetQuery,
    ArticlesPostRequest,
    CommentTreeNodeResponse,
)
from .auth import (
    AuthLoginPostRequest,
    AuthLogoutPostRequest,
    AuthRefreshPostRequest,
    AuthTokensResponse,
)
from .base import (
    ARTICLE_BODY_MAX_BYTES,
    TEXT_MAX_BYTES,
    ApiResponseModel,
    JsonObject,
    StrictBodyModel,
    StrictQueryModel,
)
from .comments import (
    CommentCreateResponse,
    CommentDataResponse,
    CommentItemResponse,
    CommentsDataGetQuery,
)
from .common import (
    AuthorPreview,
    DeletedAuthorPreview,
    OpenApiSpecResponse,
    ProblemDetails,
    ValidationErrorItem,
    ValidationProblemDetails,
)
from .health import HealthResponse
from .tags import TagsRelationQuery
from .users import (
    UserCreateResponse,
    UserMeDataResponse,
    UsersMeDeleteRequest,
    UsersMeEmailPutRequest,
    UsersMeGetQuery,
    UsersMePasswordPutRequest,
    UsersMePatchRequest,
    UsersPostRequest,
)

__all__ = [
    "ARTICLE_BODY_MAX_BYTES",
    "TEXT_MAX_BYTES",
    "ApiResponseModel",
    "ArticleCreateResponse",
    "ArticleDataResponse",
    "ArticleFullPayload",
    "ArticleItemResponse",
    "ArticlePreviewResponse",
    "ArticlesCommentsPostRequest",
    "ArticlesDataGetQuery",
    "ArticlesFeedResponse",
    "ArticlesGetQuery",
    "ArticlesPostRequest",
    "AuthLoginPostRequest",
    "AuthLogoutPostRequest",
    "AuthRefreshPostRequest",
    "AuthTokensResponse",
    "AuthorPreview",
    "CommentCreateResponse",
    "CommentDataResponse",
    "CommentItemResponse",
    "CommentTreeNodeResponse",
    "CommentsDataGetQuery",
    "DeletedAuthorPreview",
    "HealthResponse",
    "JsonObject",
    "JsonValue",
    "OpenApiSpecResponse",
    "ProblemDetails",
    "StrictBodyModel",
    "StrictQueryModel",
    "TagsRelationQuery",
    "UserCreateResponse",
    "UserMeDataResponse",
    "UsersMeDeleteRequest",
    "UsersMeEmailPutRequest",
    "UsersMeGetQuery",
    "UsersMePasswordPutRequest",
    "UsersMePatchRequest",
    "UsersPostRequest",
    "ValidationErrorItem",
    "ValidationProblemDetails",
]
