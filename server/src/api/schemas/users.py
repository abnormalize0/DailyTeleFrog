"""
Схемы запросов и ответов для пользователей (`/users`, `/users/me`, `/users/me/*`).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BeforeValidator, Field

from .base import (
    AUTH_FIELD_MAX_LENGTH,
    AVATAR_MAX_LENGTH,
    AVATAR_PATTERN,
    EMAIL_MAX_LENGTH,
    EMAIL_PATTERN,
    NICKNAME_MAX_LENGTH,
    NO_CONTROL_CHARS_PATTERN,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    TEXT_MAX_BYTES,
    USERNAME_MAX_LENGTH,
    USERNAME_PATTERN,
    ApiResponseModel,
    StrictBodyModel,
    StrictQueryModel,
    make_max_bytes_validator,
    make_not_blank_validator,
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

UserDataField = Literal[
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

_NicknameStr = Annotated[
    str,
    Field(
        max_length=NICKNAME_MAX_LENGTH,
        pattern=NO_CONTROL_CHARS_PATTERN,
        json_schema_extra={"x-not-blank": True},
    ),
    BeforeValidator(make_not_blank_validator(max_length=NICKNAME_MAX_LENGTH)),
]
_AvatarStr = Annotated[
    str,
    Field(max_length=AVATAR_MAX_LENGTH, pattern=AVATAR_PATTERN),
]
_DescriptionStr = Annotated[
    str,
    AfterValidator(make_max_bytes_validator(TEXT_MAX_BYTES)),
    Field(json_schema_extra={"x-max-bytes": TEXT_MAX_BYTES}),
]


class UsersPostRequest(StrictBodyModel):
    """Тело запроса POST /users."""

    username: str = Field(
        ...,
        min_length=3,
        max_length=USERNAME_MAX_LENGTH,
        pattern=USERNAME_PATTERN,
    )
    nickname: _NicknameStr
    email: str = Field(
        ...,
        max_length=EMAIL_MAX_LENGTH,
        pattern=EMAIL_PATTERN,
    )
    password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
    )
    avatar: _AvatarStr = ""
    description: _DescriptionStr = ""


class UserCreateResponse(ApiResponseModel):
    """Ответ 201 POST /users."""

    username: str


class UsersMeGetQuery(StrictQueryModel):
    """Query-параметры GET /users/me."""

    requested_data: list[UserDataField] = Field(
        ...,
        max_length=len(USER_DATA_FIELDS),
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

    nickname: _NicknameStr | None = None
    avatar: _AvatarStr | None = None
    description: _DescriptionStr | None = None


class UsersMeDeleteRequest(StrictBodyModel):
    """Тело запроса DELETE /users/me."""

    password: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)


class UsersMeEmailPutRequest(StrictBodyModel):
    """Тело запроса PUT /users/me/email."""

    password: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)
    email: str = Field(
        ...,
        max_length=EMAIL_MAX_LENGTH,
        pattern=EMAIL_PATTERN,
    )


class UsersMePasswordPutRequest(StrictBodyModel):
    """Тело запроса PUT /users/me/password."""

    previous_password: str = Field(..., max_length=AUTH_FIELD_MAX_LENGTH)
    new_password: str = Field(
        ...,
        min_length=PASSWORD_MIN_LENGTH,
        max_length=PASSWORD_MAX_LENGTH,
    )
