"""
Схемы запросов для подписок и блокировок тегов
(`/tags/subscription`, `/tags/blacklist`).
"""

from __future__ import annotations

from .base import StrictQueryModel, TagScalar


class TagsRelationQuery(StrictQueryModel):
    """Query-параметры PUT/DELETE /tags/subscription и /tags/blacklist."""

    # Тег передаётся в query-строке, чтобы свободно принимать спецсимволы вроде
    # '/' и '?' (например 'C/C++') без проблем маршрутизации %2F в WSGI/прокси
    # (см. decisions/0024-subscriptions-and-blacklists-rest-api.md).
    tag: TagScalar
