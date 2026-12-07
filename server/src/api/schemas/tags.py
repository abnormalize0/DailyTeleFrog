"""
Схемы запросов для подписок и блокировок тегов
(`/tags/subscription`, `/tags/blacklist`).
"""

from __future__ import annotations

from pydantic import Field

from .base import (
    NO_CONTROL_CHARS_PATTERN,
    NO_CONTROL_CHARS_REASON,
    TAG_MAX_LENGTH,
    StrictQueryModel,
    field_meta,
)


class TagsRelationQuery(StrictQueryModel):
    """Query-параметры PUT/DELETE /tags/subscription и /tags/blacklist."""

    # Тег передаётся в query-строке, чтобы свободно принимать спецсимволы вроде
    # '/' и '?' (например 'C/C++') без проблем маршрутизации %2F в WSGI/прокси
    # (см. decisions/0024-subscriptions-and-blacklists-rest-api.md).
    tag: str = Field(
        ...,
        max_length=TAG_MAX_LENGTH,
        json_schema_extra=field_meta(
            not_blank=True,
            pattern=NO_CONTROL_CHARS_PATTERN,
            pattern_reason=NO_CONTROL_CHARS_REASON,
        ),
    )
