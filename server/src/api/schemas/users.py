"""
Схемы запросов и ответов для пользователей (`/users`, `/users/me`, `/users/me/*`).
"""

from __future__ import annotations

from pydantic import Field

from .base import (
    AVATAR_MAX_LENGTH,
    AVATAR_PATTERN,
    EMAIL_MAX_LENGTH,
    EMAIL_PATTERN,
    EMAIL_PATTERN_REASON,
    NICKNAME_MAX_LENGTH,
    NO_CONTROL_CHARS_PATTERN,
    NO_CONTROL_CHARS_REASON,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    TAG_ITEM_EXTRA,
    TEXT_MAX_BYTES,
    USERNAME_MAX_LENGTH,
    USERNAME_PATTERN,
    USERNAME_PATTERN_REASON,
    ApiResponseModel,
    StrictBodyModel,
    StrictQueryModel,
    field_meta,
)

USER_DATA_FIELDS = [
    "nickname",
    "email",
    "name_history",
    "avatar",
    "sub_tags",
    "blocked_tags",
    "sub_users",
    "blocked_users",
    "description",
    "creation_date",
    "rating",
]


class UsersPostRequest(StrictBodyModel):
    """Тело запроса POST /users."""

    username: str = Field(
        ...,
        min_length=3,
        max_length=USERNAME_MAX_LENGTH,
        json_schema_extra=field_meta(
            pattern=USERNAME_PATTERN,
            pattern_reason=USERNAME_PATTERN_REASON,
        ),
    )
    nickname: str = Field(
        ...,
        max_length=NICKNAME_MAX_LENGTH,
        json_schema_extra=field_meta(
            not_blank=True,
            pattern=NO_CONTROL_CHARS_PATTERN,
            pattern_reason=NO_CONTROL_CHARS_REASON,
        ),
    )
    email: str = Field(
        ...,
        max_length=EMAIL_MAX_LENGTH,
        json_schema_extra=field_meta(
            pattern=EMAIL_PATTERN,
            pattern_reason=EMAIL_PATTERN_REASON,
        ),
    )
    password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
    )
    avatar: str = Field(
        default="",
        max_length=AVATAR_MAX_LENGTH,
        json_schema_extra=field_meta(
            pattern=AVATAR_PATTERN,
            pattern_reason=NO_CONTROL_CHARS_REASON,
        ),
    )
    description: str = Field(
        default="",
        json_schema_extra=field_meta(max_bytes=TEXT_MAX_BYTES),
    )


class UserCreateResponse(ApiResponseModel):
    """Ответ 201 POST /users."""

    username: str


class UsersMeGetQuery(StrictQueryModel):
    """Query-параметры GET /users/me."""

    requested_data: list[str] = Field(
        ...,
        json_schema_extra=field_meta(structure=USER_DATA_FIELDS),
    )


class UserMeDataResponse(ApiResponseModel):
    """Ответ 200 GET /users/me (присутствуют только запрошенные поля)."""

    nickname: str | None = None
    email: str | None = None
    name_history: list[str] | None = None
    avatar: str | None = Field(
        default=None, json_schema_extra={"nullable_response": True}
    )
    sub_tags: list[str] | None = None
    blocked_tags: list[str] | None = None
    sub_users: list[str] | None = None
    blocked_users: list[str] | None = None
    description: str | None = Field(
        default=None, json_schema_extra={"nullable_response": True}
    )
    creation_date: int | None = None
    rating: int | None = None


class UsersMePatchRequest(StrictBodyModel):
    """Тело запроса PATCH /users/me."""

    nickname: str | None = Field(
        default=None,
        max_length=NICKNAME_MAX_LENGTH,
        json_schema_extra=field_meta(
            not_blank=True,
            pattern=NO_CONTROL_CHARS_PATTERN,
            pattern_reason=NO_CONTROL_CHARS_REASON,
        ),
    )
    avatar: str | None = Field(
        default=None,
        max_length=AVATAR_MAX_LENGTH,
        json_schema_extra=field_meta(
            pattern=AVATAR_PATTERN,
            pattern_reason=NO_CONTROL_CHARS_REASON,
        ),
    )
    description: str | None = Field(
        default=None,
        json_schema_extra=field_meta(max_bytes=TEXT_MAX_BYTES),
    )
    sub_tags: list[str] | None = Field(
        default=None,
        alias="sub-tags",
        json_schema_extra=TAG_ITEM_EXTRA,
    )
    blocked_tags: list[str] | None = Field(
        default=None,
        alias="blocked-tags",
        json_schema_extra=TAG_ITEM_EXTRA,
    )
    sub_users: list[str] | None = Field(
        default=None,
        alias="sub-users",
        json_schema_extra=field_meta(item_type="str"),
    )
    blocked_users: list[str] | None = Field(
        default=None,
        alias="blocked-users",
        json_schema_extra=field_meta(item_type="str"),
    )


class UsersMeDeleteRequest(StrictBodyModel):
    """Тело запроса DELETE /users/me."""

    password: str


class UsersMeEmailPutRequest(StrictBodyModel):
    """Тело запроса PUT /users/me/email."""

    password: str
    email: str = Field(
        ...,
        max_length=EMAIL_MAX_LENGTH,
        json_schema_extra=field_meta(
            pattern=EMAIL_PATTERN,
            pattern_reason=EMAIL_PATTERN_REASON,
        ),
    )


class UsersMePasswordPutRequest(StrictBodyModel):
    """Тело запроса PUT /users/me/password."""

    previous_password: str
    new_password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
    )
