"""
Минимальный белый список для vulture: объекты фреймворка, поля Pydantic-схем
ответов (сериализуемые в JSON/OpenAPI без прямого чтения атрибутов в prod-коде)
и элементы публичного контракта `quality/`, используемые только его unit-тестами.

Все ссылки типизированы и проверяются `mypy --strict`: при переименовании или
удалении поля/символа устаревшая запись сразу сломает проверку типов.
Настоящий мёртвый код сюда добавлять запрещено.
"""

from __future__ import annotations

from guard import find_guard_violations
from quality_checks import Finding
from werkzeug.wrappers import Response as WerkzeugResponse

from src.api.schemas.articles import (
    ArticleDataResponse,
    ArticleFullPayload,
    ArticlePreviewPayload,
    ArticlePreviewResponse,
    CommentTreeNodeResponse,
)
from src.api.schemas.comments import (
    CommentDataResponse,
    CommentItemResponse,
)
from src.api.shared import cors


def _whitelist_runtime_attributes(
    article_preview: ArticlePreviewPayload,
    article_preview_resp: ArticlePreviewResponse,
    comment_tree_node: CommentTreeNodeResponse,
    article_full: ArticleFullPayload,
    article_data: ArticleDataResponse,
    comment_item: CommentItemResponse,
    comment_data: CommentDataResponse,
    finding: Finding,
) -> tuple[object, ...]:
    """Явные ссылки на поля Pydantic-ответов и датакласса `Finding` для vulture."""
    return (
        # Поля Pydantic-схем ответов (используются генератором OpenAPI и JSON-ответа).
        article_preview.image,
        article_preview_resp.likes,
        article_preview_resp.dislikes,
        comment_tree_node.likes,
        comment_tree_node.dislikes,
        article_full.likes,
        article_full.dislikes,
        article_data.likes,
        article_data.dislikes,
        comment_item.likes,
        comment_item.dislikes,
        comment_data.likes,
        comment_data.dislikes,
        # Структурное поле `Finding.file` проверяется в тестах `quality/tests/`.
        finding.file,
    )


_ = (
    # Экземпляр Flask-CORS регистрируется на приложении по факту инициализации.
    cors,
    # Атрибут ответа Werkzeug выставляется в `handle_http_exception` и читается WSGI.
    WerkzeugResponse.content_type,
    # Обёртка над `find_guard_report` для тестов `quality/tests/`.
    find_guard_violations,
    _whitelist_runtime_attributes,
)
