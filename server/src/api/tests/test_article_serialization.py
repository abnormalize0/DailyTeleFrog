"""
Тесты однократной JSON-сериализации полей `body` и `preview` при публикации
статьи (`POST /articles`): проверка отсутствия повторного `json.dumps`,
сохранения всех правил валидации и обратной совместимости вызовов с `dict`.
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
from src.api.schemas.base import TEXT_MAX_BYTES
from src.api.tests.engine_isolation import isolated_shared_engine
from src.conftest import CommitRows
from src.db import article, auth, scheme
from src.tests.helpers import user_row

# Регистрируем маршрут `/articles` на `shared.app` при импорте модуля тестов.
_ = _articles_route


def _count_json_dumps_calls(
    action: Callable[[], object],
    tracked_values: dict[str, dict[str, object]],
) -> dict[str, int]:
    """Считает реальные вызовы `json.dumps` для указанных словарей.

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


def test_parse_body_serializes_dict_fields_once() -> None:
    body_data: dict[str, object] = {
        "blocks": [{"type": "paragraph", "text": "Привет, жаба!"}]
    }
    preview_data: dict[str, object] = {"summary": "Краткое описание"}
    raw_payload = json.dumps(
        {
            "title": "Заголовок",
            "body": body_data,
            "preview": preview_data,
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

    counts = _count_json_dumps_calls(_run, {"body": body_data, "preview": preview_data})

    assert len(parsed_result) == 1
    assert counts == {"body": 1, "preview": 1}


def test_post_article_serializes_body_and_preview_once(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("ser_author"))
    with Session(db_engine) as token_session:
        access_token = auth.create_access_token(token_session, "ser_author")
        token_session.commit()

    body_data: dict[str, object] = {
        "blocks": [{"type": "header", "text": "Большая статья про игры"}],
        "version": 1,
    }
    preview_data: dict[str, object] = {"text": "Анонс статьи", "image": "cover.png"}
    raw_payload = json.dumps(
        {
            "title": "Тест однократной сериализации",
            "body": body_data,
            "preview": preview_data,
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
            _run, {"body": body_data, "preview": preview_data}
        )

    assert len(responses) == 1
    response = responses[0]
    assert response.status_code == 201
    article_id = response.get_json(force=True)["article_id"]
    assert counts == {"body": 1, "preview": 1}

    with Session(db_engine) as check_session:
        saved_article = (
            check_session.query(scheme.Article)
            .where(scheme.Article.id == article_id)
            .one()
        )
        saved_preview = (
            check_session.query(scheme.ArticlePreview)
            .where(scheme.ArticlePreview.article_id == article_id)
            .one()
        )
        assert saved_article.body == json.dumps(
            body_data, ensure_ascii=False, allow_nan=False
        )
        assert saved_preview.preview_content == json.dumps(
            preview_data, ensure_ascii=False, allow_nan=False
        )


def test_parse_body_rejects_oversized_preview_and_serializes_once() -> None:
    body_data: dict[str, object] = {"text": "ok"}
    preview_data: dict[str, object] = {"text": "я" * (TEXT_MAX_BYTES // 2)}
    raw_payload = json.dumps(
        {"title": "Заголовок", "body": body_data, "preview": preview_data},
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

    counts = _count_json_dumps_calls(_run, {"body": body_data, "preview": preview_data})

    assert counts == {"body": 1, "preview": 1}
    assert responses[0].status_code == 422
    problem = responses[0].get_json(force=True)
    assert problem["errors"] == [
        {"pointer": "/preview", "detail": f"must be at most {TEXT_MAX_BYTES} bytes"}
    ]


def test_parse_body_keeps_blank_unicode_and_nul_validation_for_body_and_preview() -> (
    None
):
    with shared.app.test_request_context(
        data='{"title": "Заголовок", "body": {}, "preview": {}}',
        content_type="application/json",
    ):
        parsed, error = validation.parse_body(ArticlesPostRequest)
    assert parsed is None
    assert error is not None
    assert error.status_code == 422
    assert error.get_json(force=True)["errors"] == [
        {"pointer": "/body", "detail": "must not be blank"}
    ]

    with shared.app.test_request_context(
        data='{"title": "Заголовок", "body": {"t": "\\ud800"}, "preview": {"p": 1}}',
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
        '{"title": "Заголовок", "body": {"t": "ok"}, "preview": {"p": "a\\u0000b"}}'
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
        {"pointer": "/preview", "detail": "must be valid Unicode text"}
    ]


def test_backend_post_article_and_db_post_accept_dicts(
    session: Session, add_user: Callable[[str], str]
) -> None:
    author = add_user("dict_author")
    body_dict: dict[str, object] = {"text": "Прямой вызов с dict"}
    preview_dict: dict[str, object] = {"summary": "Превью"}

    status, backend_article_id = backend.post_article(
        session, author, "Через backend", body_dict, preview_dict, ["tag1"]
    )
    assert not status.is_error
    assert backend_article_id is not None

    db_article_id = article.post(session, "Через db", body_dict, author, preview_dict)

    for art_id in (backend_article_id, db_article_id):
        saved = session.query(scheme.Article).where(scheme.Article.id == art_id).one()
        saved_preview = (
            session.query(scheme.ArticlePreview)
            .where(scheme.ArticlePreview.article_id == art_id)
            .one()
        )
        assert saved.body == json.dumps(body_dict, ensure_ascii=False, allow_nan=False)
        assert saved_preview.preview_content == json.dumps(
            preview_dict, ensure_ascii=False, allow_nan=False
        )
