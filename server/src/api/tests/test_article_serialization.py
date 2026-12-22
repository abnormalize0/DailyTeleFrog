"""
Тесты однократной JSON-сериализации полей `body` и `article_preview` при
публикации статьи (`POST /articles`): проверка отсутствия повторного
`json.dumps`, сохранения всех правил валидации и прямой записи через `backend`/`db`.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import os
import sys
from types import FrameType

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from src import backend
from src.api import shared, validation
from src.api.routes import articles as _articles_route
from src.api.schemas.articles import ArticlesPostRequest
from src.api.schemas.base import ARTICLE_PREVIEW_TEXT_MAX_LENGTH
from src.api.tests.engine_isolation import isolated_shared_engine
from src.conftest import CommitRows
from src.db import article, auth, scheme
from src.tests.helpers import user_row

# Регистрируем маршрут `/articles` на `shared.app` при импорте модуля тестов.
_ = _articles_route


def _count_json_dumps_calls(
    action: Callable[[], object],
    tracked_values: dict[str, object],
) -> dict[str, int]:
    """Считает реальные вызовы `json.dumps` для указанных значений.

    Использует `sys.setprofile`, чтобы отслеживать вызовы без моков и без
    подмены функций стандартной библиотеки.
    """
    counts = {name: 0 for name in tracked_values}
    dumps_code = json.dumps.__code__

    def _profiler(frame: FrameType, event: str, _arg: object) -> None:
        if event != "call" or frame.f_code is not dumps_code:
            return
        obj = frame.f_locals.get("obj")
        for name, expected in tracked_values.items():
            if obj == expected:
                counts[name] += 1

    previous = sys.getprofile()
    sys.setprofile(_profiler)
    try:
        action()
    finally:
        sys.setprofile(previous)
    return counts


def test_parse_body_serializes_body_and_preview_once() -> None:
    body_data: list[dict[str, str]] = [{"type": "text", "content": "Привет, жаба!"}]
    preview_data: dict[str, str] = {
        "text": "Краткое описание",
        "image": "https://cdn.example.com/cover.png",
    }
    raw_payload = json.dumps(
        {
            "title": "Заголовок",
            "body": body_data,
            "preview_text": preview_data["text"],
            "preview_image": preview_data["image"],
            "tags": ["rpg"],
        },
        ensure_ascii=False,
    )
    parsed_result: list[ArticlesPostRequest | None] = []

    def _run() -> None:
        with shared.app.test_request_context(
            data=raw_payload, content_type="application/json"
        ):
            parsed, error = validation.parse_body(ArticlesPostRequest)
            assert error is None
            assert parsed is not None
            parsed_result.append(parsed)

    counts = _count_json_dumps_calls(
        _run, {"body": body_data, "article_preview": preview_data}
    )

    assert len(parsed_result) == 1
    assert counts == {"body": 1, "article_preview": 1}


def test_post_article_serializes_body_and_preview_once(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("ser_author"))
    with Session(db_engine) as token_session:
        access_token = auth.create_access_token(token_session, "ser_author")
        token_session.commit()

    body_data: list[dict[str, str]] = [
        {"type": "heading", "content": "Большая статья про игры"},
        {"type": "text", "content": "Первый абзац"},
    ]
    preview_data: dict[str, str] = {
        "text": "Анонс статьи",
        "image": "https://cdn.example.com/cover.png",
    }
    raw_payload = json.dumps(
        {
            "title": "Тест однократной сериализации",
            "body": body_data,
            "preview_text": preview_data["text"],
            "preview_image": preview_data["image"],
            "tags": ["indie"],
        },
        ensure_ascii=False,
    )
    client = shared.app.test_client()
    responses = []

    def _run() -> None:
        resp = client.post(
            "/articles",
            data=raw_payload,
            content_type="application/json",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        responses.append(resp)

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        counts = _count_json_dumps_calls(
            _run, {"body": body_data, "article_preview": preview_data}
        )

    assert len(responses) == 1
    response = responses[0]
    assert response.status_code == 201
    article_id = response.get_json(force=True)["article_id"]
    assert counts == {"body": 1, "article_preview": 1}

    with Session(db_engine) as check_session:
        saved_article = (
            check_session.query(scheme.Article)
            .where(scheme.Article.id == article_id)
            .one()
        )
        assert saved_article.body == json.dumps(
            body_data, ensure_ascii=False, allow_nan=False
        )
        assert saved_article.article_preview == json.dumps(
            preview_data, ensure_ascii=False, allow_nan=False
        )


def test_parse_body_rejects_oversized_preview_without_serializing() -> None:
    body_data: list[dict[str, str]] = [{"type": "text", "content": "ok"}]
    raw_payload = json.dumps(
        {
            "title": "Заголовок",
            "body": body_data,
            "preview_text": "я" * (ARTICLE_PREVIEW_TEXT_MAX_LENGTH + 1),
        },
        ensure_ascii=False,
    )
    responses = []

    def _run() -> None:
        with shared.app.test_request_context(
            data=raw_payload, content_type="application/json"
        ):
            parsed, error = validation.parse_body(ArticlesPostRequest)
            assert parsed is None
            assert error is not None
            responses.append(error)

    counts = _count_json_dumps_calls(_run, {"body": body_data})

    assert counts == {"body": 0}
    assert responses[0].status_code == 422
    problem = responses[0].get_json(force=True)
    assert problem["errors"] == [
        {
            "pointer": "/preview_text",
            "detail": f"must be at most {ARTICLE_PREVIEW_TEXT_MAX_LENGTH} characters",
        }
    ]


def test_parse_body_keeps_blank_unicode_and_nul_validation_for_body_and_preview() -> (
    None
):
    with shared.app.test_request_context(
        data='{"title": "Заголовок", "body": [], "preview_text": "ok"}',
        content_type="application/json",
    ):
        parsed, error = validation.parse_body(ArticlesPostRequest)
    assert parsed is None
    assert error is not None
    assert error.status_code == 422
    assert error.get_json(force=True)["errors"] == [
        {"pointer": "/body", "detail": "must contain at least 1 item"}
    ]

    with shared.app.test_request_context(
        data=(
            '{"title": "Заголовок", "body": [{"type": "text", "content": "\\ud800"}], '
            '"preview_text": "ok"}'
        ),
        content_type="application/json",
    ):
        parsed, error = validation.parse_body(ArticlesPostRequest)
    assert parsed is None
    assert error is not None
    assert error.status_code == 422
    assert error.get_json(force=True)["errors"] == [
        {"pointer": "/body", "detail": "must be valid Unicode text"}
    ]

    nul_payload = (
        '{"title": "Заголовок", "body": [{"type": "text", "content": "ok"}], '
        '"preview_text": "a\\u0000b"}'
    )
    with shared.app.test_request_context(
        data=nul_payload,
        content_type="application/json",
    ):
        parsed, error = validation.parse_body(ArticlesPostRequest)
    assert parsed is None
    assert error is not None
    assert error.status_code == 422
    assert error.get_json(force=True)["errors"] == [
        {"pointer": "/preview_text", "detail": "must be valid Unicode text"}
    ]


def test_backend_post_article_and_db_post_accept_python_structures(
    session: Session, add_user: Callable[[str], str]
) -> None:
    author = add_user("dict_author")
    body_blocks: list[dict[str, str]] = [
        {"type": "text", "content": "Прямой вызов со списком блоков"}
    ]
    preview_dict: dict[str, str] = {"text": "Превью", "image": ""}

    status, backend_article_id = backend.post_article(
        session, author, "Через backend", body_blocks, preview_dict, ["tag1"]
    )
    assert not status.is_error
    assert backend_article_id is not None

    db_article_id = article.post(session, "Через db", body_blocks, author, preview_dict)

    for art_id in (backend_article_id, db_article_id):
        saved = session.query(scheme.Article).where(scheme.Article.id == art_id).one()
        assert saved.body == json.dumps(
            body_blocks, ensure_ascii=False, allow_nan=False
        )
        assert saved.article_preview == json.dumps(
            preview_dict, ensure_ascii=False, allow_nan=False
        )
