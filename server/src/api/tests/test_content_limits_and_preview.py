"""
Unit-тесты обновлённых лимитов контента (степени двойки), структурированного
блочного `body`, проверки URL (`image`/`video`/`preview_image`/`avatar`) и
контракта `article_preview` (см. decisions/0032).
"""

from __future__ import annotations

import pytest

from src.api import schemas, shared, validation
from src.db import scheme


def _valid_url(length: int) -> str:
    """Строит валидный HTTPS URL ровно указанной длины в символах."""
    prefix = "https://cdn.example.com/"
    assert length >= len(prefix)
    return prefix + ("a" * (length - len(prefix)))


def test_articles_post_accepts_all_block_types_and_exact_limits() -> None:
    """Позитивный тест на точных границах: 64 блока × 2048 символов всех 5 типов,
    заголовок 256 символов, `preview_text` и `preview_image` по 2048 символов.
    """
    blocks: list[dict[str, str]] = [
        {"type": "text", "content": "ф" * 2048},
        {"type": "heading", "content": "З" * 2048},
        {"type": "rating", "content": "Оценка 9/10\nПлюсы: геймплей"},
        {
            "type": "video",
            "content": "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10",
        },
        {"type": "image", "content": _valid_url(2048)},
    ]
    blocks.extend({"type": "text", "content": "🐸" * 2048} for _ in range(59))
    assert len(blocks) == 64

    parsed, errors = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "З" * 256,
            "body": blocks,
            "preview_text": "Т" * 2048,
            "preview_image": _valid_url(2048),
            "tags": ["т" * 64 for _ in range(30)],
        },
    )
    assert errors == []
    assert parsed is not None


def test_articles_post_accepts_preview_text_only_or_preview_image_only() -> None:
    """Позитивный тест: допускается только `preview_text` (без картинки-превью)
    или только `preview_image` (пост из одной картинки без текста превью).
    """
    parsed_text_only, errors_text = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Только текст",
            "body": [{"type": "text", "content": "Абзац 1\nАбзац 2"}],
            "preview_text": "Короткий анонс\nвторая строка",
        },
    )
    assert errors_text == []
    assert parsed_text_only is not None

    parsed_image_only, errors_img = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Мем из одной картинки",
            "body": [{"type": "image", "content": "https://cdn.example.com/meme.png"}],
            "preview_image": "https://cdn.example.com/meme-preview.png",
        },
    )
    assert errors_img == []
    assert parsed_image_only is not None


def test_articles_post_rejects_missing_both_preview_fields() -> None:
    """Негативный тест: если не заданы ни `preview_text`, ни `preview_image`,
    даже при наличии текстового и картиночного блоков в `body`, запрос отклоняется.
    """
    for extra in (
        {},
        {"preview_text": ""},
        {"preview_image": ""},
        {"preview_text": "", "preview_image": ""},
    ):
        parsed, errors = validation.validate_model(
            schemas.ArticlesPostRequest,
            {
                "title": "Без превью",
                "body": [
                    {"type": "text", "content": "Текст статьи"},
                    {"type": "image", "content": "https://cdn.example.com/pic.png"},
                ],
                **extra,
            },
        )
        assert parsed is None
        assert errors
        assert any(
            err["pointer"] == "/preview_text"
            and "preview_text or preview_image" in err["detail"]
            for err in errors
        ), errors


def test_articles_post_rejects_limit_and_block_violations() -> None:
    """Негативный тест: превышения `N + 1`, пустой `body`, неверный тип блока,
    управляющие символы в `heading`, пустой/пробельный `preview_text` и битые URL.
    """
    base: dict[str, object] = {
        "title": "Валидный заголовок",
        "body": [{"type": "text", "content": "Текст"}],
        "preview_text": "Анонс",
    }

    cases: list[tuple[dict[str, object], str, str]] = [
        ({**base, "title": "t" * 257}, "/title", "must be at most 256 characters"),
        ({**base, "body": []}, "/body", "must contain at least 1"),
        (
            {**base, "body": [{"type": "text", "content": "ok"}] * 65},
            "/body",
            "must contain at most 64 items",
        ),
        (
            {**base, "body": [{"type": "unknown", "content": "ok"}]},
            "/body/0/type",
            "must be one of",
        ),
        (
            {**base, "body": [{"type": "text", "content": "x" * 2049}]},
            "/body/0/content",
            "must be at most 2048 characters",
        ),
        (
            {**base, "body": [{"type": "text", "content": "   \t\n"}]},
            "/body/0/content",
            "must not be blank",
        ),
        (
            {**base, "body": [{"type": "heading", "content": "Строка 1\nСтрока 2"}]},
            "/body/0/content",
            "must not contain control characters",
        ),
        (
            {**base, "body": [{"type": "heading", "content": "Заголовок\n"}]},
            "/body/0/content",
            "must not contain control characters",
        ),
        (
            {
                **base,
                "body": [
                    {"type": "image", "content": "https://cdn.example.com/a.png\n"}
                ],
            },
            "/body/0/content",
            "must be a valid http(s) URL",
        ),
        (
            {
                **base,
                "body": [
                    {
                        "type": "video",
                        "content": "https://www.youtube.com/watch?v=1\n",
                    }
                ],
            },
            "/body/0/content",
            "must be a valid http(s) URL",
        ),
        (
            {**base, "preview_text": "   \t\u200b"},
            "/preview_text",
            "must not be blank",
        ),
        (
            {**base, "preview_text": "p" * 2049},
            "/preview_text",
            "must be at most 2048 characters",
        ),
        (
            {**base, "preview_image": _valid_url(2049)},
            "/preview_image",
            "must be at most 2048 characters",
        ),
        (
            {**base, "tags": [f"tag{i}" for i in range(31)]},
            "/tags",
            "must contain at most 30 items",
        ),
    ]
    for payload, expected_pointer, expected_prefix in cases:
        parsed, errors = validation.validate_model(schemas.ArticlesPostRequest, payload)
        assert parsed is None, payload
        by_pointer = {err["pointer"]: err["detail"] for err in errors}
        assert by_pointer.get(expected_pointer, "").startswith(expected_prefix), (
            expected_pointer,
            errors,
        )


@pytest.mark.parametrize(
    "bad_url",
    [
        "not-a-url",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "ftp://example.com/file.mp4",
        "https://",
        "https://nodot/file.png",
        "https://example.com/with space.png",
        "https://example.com/line\nbreak.png",
    ],
)
def test_url_fields_reject_invalid_urls(bad_url: str) -> None:
    """Негативный тест: `image`, `video`, `preview_image` и `avatar` отклоняют
    невалидные или небезопасные URL.
    """
    for block_type in ("image", "video"):
        parsed, errors = validation.validate_model(
            schemas.ArticlesPostRequest,
            {
                "title": "URL test",
                "body": [{"type": block_type, "content": bad_url}],
                "preview_text": "ok",
            },
        )
        assert parsed is None
        assert any(err["pointer"] == "/body/0/content" for err in errors), errors

    parsed_img, errors_img = validation.validate_model(
        schemas.ArticlesPostRequest,
        {
            "title": "Preview URL test",
            "body": [{"type": "text", "content": "ok"}],
            "preview_text": "ok",
            "preview_image": bad_url,
        },
    )
    assert parsed_img is None
    assert any(err["pointer"] == "/preview_image" for err in errors_img), errors_img

    parsed_avatar, errors_avatar = validation.validate_model(
        schemas.UsersMePatchRequest,
        {"avatar": bad_url},
    )
    assert parsed_avatar is None
    assert any(err["pointer"] == "/avatar" for err in errors_avatar), errors_avatar


def test_comment_and_user_updated_limits() -> None:
    """Проверяет новые границы `Comment.text` (2048), `User.description` (1024)
    и `User.avatar` (2048, URL или пустая строка).
    """
    parsed_comment, err_comment = validation.validate_model(
        schemas.ArticlesCommentsPostRequest,
        {"text": "🐸" * 2048, "parent": -1},
    )
    assert err_comment == []
    assert parsed_comment is not None

    parsed_comment_over, err_comment_over = validation.validate_model(
        schemas.ArticlesCommentsPostRequest,
        {"text": "x" * 2049, "parent": -1},
    )
    assert parsed_comment_over is None
    assert err_comment_over == [
        {"pointer": "/text", "detail": "must be at most 2048 characters"}
    ]

    parsed_user, err_user = validation.validate_model(
        schemas.UsersMePatchRequest,
        {
            "description": "🐸" * 1024,
            "avatar": _valid_url(2048),
        },
    )
    assert err_user == []
    assert parsed_user is not None

    parsed_avatar_reset, err_reset = validation.validate_model(
        schemas.UsersMePatchRequest,
        {"avatar": ""},
    )
    assert err_reset == []
    assert parsed_avatar_reset is not None

    parsed_user_over, err_user_over = validation.validate_model(
        schemas.UsersMePatchRequest,
        {
            "description": "d" * 1025,
            "avatar": _valid_url(2049),
        },
    )
    assert parsed_user_over is None
    by_pointer = {err["pointer"]: err["detail"] for err in err_user_over}
    assert by_pointer["/description"] == "must be at most 1024 characters"
    assert by_pointer["/avatar"] == "must be at most 2048 characters"


def test_schema_and_response_contracts_use_article_preview_and_2mib_limit() -> None:
    """Проверяет удаление таблицы `article_preview`, наличие колонки
    `articles.article_preview`, ключ `article_preview` в схемах ответов и
    снижение `MAX_CONTENT_LENGTH` до 2 МиБ.
    """
    assert "article_preview" not in scheme.Base.metadata.tables
    assert "article_preview" in scheme.Article.__table__.columns
    assert "article_preview" in schemas.ArticlePreviewResponse.model_fields
    assert "preview_content" not in schemas.ArticlePreviewResponse.model_fields
    assert "article_preview" in schemas.ArticleFullPayload.model_fields
    assert "preview" not in schemas.ArticleFullPayload.model_fields
    preview_model = schemas.ArticlePreviewPayload(
        text="Анонс", image="https://cdn.example.com/c.png"
    )
    assert preview_model.text == "Анонс"
    assert preview_model.image == "https://cdn.example.com/c.png"
    assert shared.MAX_CONTENT_LENGTH == 2 * 1024 * 1024
