"""
Пакет типизированных Pydantic v2 схем запросов и ответов REST API.
"""

from pydantic import JsonValue

from .articles import (
    ArticleBlock,
    ArticleBlockResponse,
    ArticleCreateResponse,
    ArticleDataResponse,
    ArticleFullPayload,
    ArticleItemResponse,
    ArticlePreviewPayload,
    ArticlePreviewResponse,
    ArticlesCommentsPostRequest,
    ArticlesDataGetQuery,
    ArticlesFeedResponse,
    ArticlesItemGetQuery,
    ArticlesNewGetQuery,
    ArticlesPersonalGetQuery,
    ArticlesPopularGetQuery,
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
    ApiResponseModel,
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
    "ApiResponseModel",
    "ArticleBlock",
    "ArticleBlockResponse",
    "ArticleCreateResponse",
    "ArticleDataResponse",
    "ArticleFullPayload",
    "ArticleItemResponse",
    "ArticlePreviewPayload",
    "ArticlePreviewResponse",
    "ArticlesCommentsPostRequest",
    "ArticlesDataGetQuery",
    "ArticlesFeedResponse",
    "ArticlesItemGetQuery",
    "ArticlesNewGetQuery",
    "ArticlesPersonalGetQuery",
    "ArticlesPopularGetQuery",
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
