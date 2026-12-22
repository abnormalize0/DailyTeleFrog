"""
Тесты чтения статей (`GET /articles/{id}`, `GET /articles`, `GET /articles/{id}/data`)
без повторной JSON-десериализации/сериализации для полей `body` и `article_preview`.
"""

from __future__ import annotations

from collections.abc import Callable
import gc
import json
import os
import sys
import time
import tracemalloc
from types import FrameType

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from src import backend
from src.api import shared
from src.api.routes import (
    articles as _articles_route,
    articles_data as _articles_data_route,
    articles_item as _articles_item_route,
)
from src.api.schemas.articles import ARTICLE_DATA_FIELDS
from src.api.schemas.base import (
    ARTICLE_BLOCK_CONTENT_MAX_LENGTH,
    ARTICLE_BODY_MAX_BLOCKS,
    ARTICLE_PREVIEW_IMAGE_MAX_LENGTH,
    ARTICLE_PREVIEW_TEXT_MAX_LENGTH,
)
from src.api.text_rules import (
    validate_raw_json_array_bytes,
    validate_raw_json_object_bytes,
)
from src.api.tests.engine_isolation import isolated_shared_engine
from src.conftest import CommitRows
from src.db import article, auth, comment, scheme
from src.tests.helpers import user_row

# Регистрируем маршруты статей на `shared.app` при импорте модуля тестов.
_ = (_articles_route, _articles_item_route, _articles_data_route)


def _profile_json_calls(
    action: Callable[[], object],
    *,
    tracked_strings: set[str],
    tracked_values: list[object],
) -> dict[str, int]:
    """Считает реальные вызовы `json.loads` и `json.dumps` для целевых значений.

    Использует `sys.setprofile` без моков и без подмены функций стандартной
    библиотеки.
    """
    counts = {"loads": 0, "dumps": 0}
    loads_code = json.loads.__code__
    dumps_code = json.dumps.__code__

    def _profiler(frame: FrameType, event: str, _arg: object) -> None:
        if event != "call":
            return
        code = frame.f_code
        if code is loads_code:
            raw = frame.f_locals.get("s")
            if isinstance(raw, str) and raw in tracked_strings:
                counts["loads"] += 1
        elif code is dumps_code:
            obj = frame.f_locals.get("obj")
            if any(obj == expected for expected in tracked_values):
                counts["dumps"] += 1
            elif isinstance(obj, dict):
                candidates: list[object] = list(obj.values())
                articles_val = obj.get("articles")
                if isinstance(articles_val, list):
                    for item in articles_val:
                        if isinstance(item, dict) and "article_preview" in item:
                            candidates.append(item["article_preview"])
                for val in candidates:
                    if any(val == expected for expected in tracked_values):
                        counts["dumps"] += 1
                        break

    previous = sys.getprofile()
    sys.setprofile(_profiler)
    try:
        action()
    finally:
        sys.setprofile(previous)
    return counts


def test_get_article_avoids_json_loads_and_dumps_for_body_and_preview(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("read_author"), user_row("read_viewer"))
    body_data: list[dict[str, str]] = [
        {
            "type": "text",
            "content": 'Обзор "BioShock Infinity" и \\"NaN\\" в JS \\\\',
        },
        {"type": "rating", "content": "Оценка 10/10, без NaN и Infinity"},
    ]
    preview_data: dict[str, str] = {
        "text": "Короткое превью про BioShock Infinity",
        "image": "https://cdn.example.com/cover.png",
    }
    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Заголовок статьи",
            body_data,
            "read_author",
            preview_data,
        )
        assert not article.add_tags(
            setup_session, ["rpg", "indie"], article_id
        ).is_error
        assert not article.like(setup_session, article_id, "read_viewer").is_error
        status_c, comment_id = comment.add(
            setup_session, article_id, -1, "Отличная статья!", "read_viewer"
        )
        assert not status_c.is_error and comment_id is not None
        access_token = auth.create_access_token(setup_session, "read_viewer")
        saved_article = (
            setup_session.query(scheme.Article)
            .where(scheme.Article.id == article_id)
            .one()
        )
        body_raw = saved_article.body
        preview_raw = saved_article.article_preview
        setup_session.commit()

    client = shared.app.test_client()
    responses = []

    def _run() -> None:
        resp = client.get(
            f"/articles/{article_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        responses.append(resp)

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        counts = _profile_json_calls(
            _run,
            tracked_strings={body_raw, preview_raw},
            tracked_values=[body_data, preview_data],
        )

    assert len(responses) == 1
    response = responses[0]
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert counts == {"loads": 0, "dumps": 0}

    parsed = json.loads(response.get_data(as_text=True))
    art = parsed["article"]
    assert art["title"] == "Заголовок статьи"
    assert art["body"] == body_data
    assert art["article_preview"] == preview_data
    assert art["likes"] == 1
    assert art["dislikes"] == 0
    assert art["rating"] == 1
    assert art["is_liked"] is True
    assert art["is_disliked"] is False
    assert art["comments_count"] == 1
    assert len(art["comments"]) == 1
    assert art["comments"][0]["text"] == "Отличная статья!"
    assert sorted(art["tags"]) == ["indie", "rpg"]
    assert art["author_preview"]["username"] == "read_author"


def test_get_article_max_64x2048_body_performance_and_memory(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("big_author"))
    blocks: list[dict[str, str]] = [
        {
            "type": "text",
            "content": f"#{idx:02d}" + ("🐸" * (ARTICLE_BLOCK_CONTENT_MAX_LENGTH - 3)),
        }
        for idx in range(ARTICLE_BODY_MAX_BLOCKS)
    ]
    body_raw = json.dumps(blocks, ensure_ascii=False, allow_nan=False)
    body_utf8_bytes = len(body_raw.encode("utf-8"))
    assert body_utf8_bytes > 500_000

    preview_dict: dict[str, str] = {
        "text": "Большой лонгрид 64×2048",
        "image": "https://cdn.example.com/longread.png",
    }
    preview_raw = json.dumps(preview_dict, ensure_ascii=False, allow_nan=False)

    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Лонгрид 64×2048",
            article.SerializedJson(body_raw),
            "big_author",
            article.SerializedJson(preview_raw),
        )
        setup_session.commit()

    client = shared.app.test_client()
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        http_response = client.get(f"/articles/{article_id}")

    assert http_response.status_code == 200
    assert http_response.mimetype == "application/json"

    with Session(db_engine) as read_session:
        status, loaded_article = backend.get_article(
            read_session, article_id, None, raw_json=True
        )
    assert not status.is_error
    assert loaded_article is not None

    _ = _articles_item_route._build_article_item_response(loaded_article)

    fresh_body = "".join([body_raw[:10], body_raw[10:]])
    timed_article = {**loaded_article, "body": article.SerializedJson(fresh_body)}
    gc.collect()
    t0 = time.perf_counter()
    built_response = _articles_item_route._build_article_item_response(timed_article)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert built_response.status_code == 200

    fresh_body_mem = "".join([body_raw[:10], body_raw[10:]])
    mem_article = {**loaded_article, "body": article.SerializedJson(fresh_body_mem)}
    gc.collect()
    tracemalloc.start()
    mem_response = _articles_item_route._build_article_item_response(mem_article)
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert mem_response.status_code == 200

    assert (
        elapsed_ms <= 50.0
    ), f"Response assembly for max 64x2048 body took {elapsed_ms:.1f} ms"
    assert peak_bytes <= 3 * body_utf8_bytes, (
        f"Peak RAM {peak_bytes / (1024 * 1024):.2f} MB exceeded 3x "
        f"({3 * body_utf8_bytes / (1024 * 1024):.2f} MB)"
    )

    parsed = json.loads(http_response.get_data(as_text=True))
    assert parsed["article"]["title"] == "Лонгрид 64×2048"
    assert parsed["article"]["article_preview"] == preview_dict
    assert len(parsed["article"]["body"]) == ARTICLE_BODY_MAX_BLOCKS
    assert parsed["article"]["body"][0]["content"].startswith("#00")
    assert parsed["article"]["body"][-1]["content"].startswith("#63")


def test_get_articles_feed_avoids_reserialization_and_meets_50_item_budget(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("feed_author"))
    url_prefix = "https://cdn.example.com/covers/"
    tracked_strings: set[str] = set()
    tracked_values: list[object] = []
    expected_preview_by_id: dict[int, dict[str, str]] = {}

    with Session(db_engine) as setup_session:
        for idx in range(50):
            preview_obj = {
                "text": f"#{idx:02d} " + ("п" * (ARTICLE_PREVIEW_TEXT_MAX_LENGTH - 4)),
                "image": url_prefix
                + f"{idx:02d}-"
                + ("a" * (ARTICLE_PREVIEW_IMAGE_MAX_LENGTH - len(url_prefix) - 3)),
            }
            item_raw = json.dumps(preview_obj, ensure_ascii=False, allow_nan=False)
            art_id = article.post(
                setup_session,
                f"Статья ленты #{idx}",
                article.SerializedJson('[{"type":"text","content":"ok"}]'),
                "feed_author",
                article.SerializedJson(item_raw),
            )
            tracked_strings.add(item_raw)
            if idx < 3:
                tracked_values.append(preview_obj)
                expected_preview_by_id[art_id] = preview_obj
        setup_session.commit()

    client = shared.app.test_client()
    responses = []

    def _run() -> None:
        responses.append(client.get("/articles?limit=50"))

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        counts = _profile_json_calls(
            _run,
            tracked_strings=tracked_strings,
            tracked_values=tracked_values,
        )

    assert counts == {"loads": 0, "dumps": 0}
    assert len(responses) == 1
    http_resp = responses[0]
    assert http_resp.status_code == 200
    assert http_resp.mimetype == "application/json"

    with Session(db_engine) as read_session:
        st_f, loaded_feed = backend.feed_get(
            read_session,
            None,
            50,
            None,
            True,
            "creation_date",
            "descending",
            {},
            {},
            raw_json=True,
        )
    assert not st_f.is_error
    assert loaded_feed is not None

    _ = _articles_route._build_feed_response(loaded_feed)
    gc.collect()
    t0 = time.perf_counter()
    built_feed = _articles_route._build_feed_response(loaded_feed)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert built_feed.status_code == 200
    assert (
        elapsed_ms <= 50.0
    ), f"Feed response assembly for 50 max previews took {elapsed_ms:.1f} ms"

    payload = json.loads(http_resp.get_data(as_text=True))
    assert payload["has_more"] is False
    assert payload["next_cursor"] is None
    assert len(payload["articles"]) == 50
    by_id = {item["id"]: item for item in payload["articles"]}
    for art_id, expected_preview in expected_preview_by_id.items():
        assert by_id[art_id]["article_preview"] == expected_preview


def test_get_articles_empty_feed_returns_valid_json(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    _ = (db_engine, commit_rows)
    client = shared.app.test_client()
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        response = client.get("/articles?limit=10")

    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert json.loads(response.get_data(as_text=True)) == {
        "articles": [],
        "next_cursor": None,
        "has_more": False,
    }


@pytest.mark.parametrize(
    "corrupted_json",
    [
        "{broken",
        '{"ok": 1} trailing',
        "[1, 2, 3]",
        '"just a string"',
        "123",
        "null",
        "",
        '{"score": NaN}',
        '{"score": Infinity}',
        '{"score": -Infinity}',
    ],
)
def test_corrupted_json_in_db_returns_500_for_article_and_feed(
    db_engine: Engine,
    commit_rows: CommitRows,
    corrupted_json: str,
) -> None:
    commit_rows(user_row("corrupt_author"))
    with Session(db_engine) as setup_session:
        bad_body_id = article.post(
            setup_session,
            "Битое тело",
            article.SerializedJson('[{"type": "text", "content": "ok"}]'),
            "corrupt_author",
            article.SerializedJson('{"text": "ok", "image": ""}'),
        )
        setup_session.query(scheme.Article).where(
            scheme.Article.id == bad_body_id
        ).update({scheme.Article.body: corrupted_json})
        setup_session.commit()

    client = shared.app.test_client()
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        body_resp = client.get(f"/articles/{bad_body_id}")

    assert body_resp.status_code == 500
    assert body_resp.mimetype == "application/problem+json"
    body_problem = body_resp.get_json(force=True)
    assert body_problem["type"] == "/errors/internal-error"
    assert body_problem["detail"] == "Unexpected error"

    with Session(db_engine) as setup_session:
        setup_session.query(scheme.Article).where(
            scheme.Article.id == bad_body_id
        ).update(
            {
                scheme.Article.body: '[{"type": "text", "content": "ok"}]',
                scheme.Article.article_preview: corrupted_json,
            }
        )
        setup_session.commit()

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        preview_item_resp = client.get(f"/articles/{bad_body_id}")
        preview_feed_resp = client.get("/articles?limit=10")

    for resp in (preview_item_resp, preview_feed_resp):
        assert resp.status_code == 500
        assert resp.mimetype == "application/problem+json"
        problem = resp.get_json(force=True)
        assert problem["type"] == "/errors/internal-error"
        assert problem["detail"] == "Unexpected error"


def test_get_article_data_rejects_body_and_preview_and_reads_scalars(
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    commit_rows(user_row("data_author"))
    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Статья для /data",
            [{"type": "text", "content": "heavy"}],
            "data_author",
            {"text": "preview", "image": ""},
        )
        setup_session.commit()

    client = shared.app.test_client()
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        for unsupported in ("preview", "article_preview", "body"):
            bad_resp = client.get(
                f"/articles/{article_id}/data?requested_data={unsupported}"
            )
            assert bad_resp.status_code == 422
            assert bad_resp.mimetype == "application/problem+json"

        query = "&".join(f"requested_data={field}" for field in ARTICLE_DATA_FIELDS)
        ok_resp = client.get(f"/articles/{article_id}/data?{query}")

    assert ok_resp.status_code == 200
    payload = ok_resp.get_json(force=True)
    assert set(payload.keys()) == set(ARTICLE_DATA_FIELDS)


def test_direct_backend_and_db_read_calls_preserve_python_compatibility(
    session: Session,
    add_user: Callable[[str], str],
) -> None:
    add_user("compat_author")
    body_blocks: list[dict[str, str]] = [{"type": "text", "content": "compat"}]
    preview_dict: dict[str, str] = {"text": "compat preview", "image": ""}
    article_id = article.post(
        session, "Compat", body_blocks, "compat_author", preview_dict
    )

    previews = article.previews_by_ids(session, [article_id], None)
    assert previews[article_id]["article_preview"] == preview_dict

    st_a, loaded_article = backend.get_article(session, article_id, None)
    assert not st_a.is_error
    assert loaded_article is not None
    assert loaded_article["body"] == body_blocks
    assert loaded_article["article_preview"] == preview_dict

    st_f, loaded_feed = backend.feed_get(
        session, None, 10, None, True, "creation_date", "descending", {}, {}
    )
    assert not st_f.is_error
    assert loaded_feed is not None
    articles_list = loaded_feed["articles"]
    assert isinstance(articles_list, list)
    assert articles_list[0]["article_preview"] == preview_dict

    # Режим raw_json=True возвращает сырую JSON-строку без json.loads.
    expected_body_raw = json.dumps(body_blocks, ensure_ascii=False, allow_nan=False)
    expected_preview_raw = json.dumps(preview_dict, ensure_ascii=False, allow_nan=False)

    raw_previews = article.previews_by_ids(session, [article_id], None, raw_json=True)
    assert raw_previews[article_id]["article_preview"] == expected_preview_raw

    st_a_raw, raw_article = backend.get_article(
        session, article_id, None, raw_json=True
    )
    assert not st_a_raw.is_error
    assert raw_article is not None
    assert raw_article["body"] == expected_body_raw
    assert raw_article["article_preview"] == expected_preview_raw

    st_f_raw, raw_feed = backend.feed_get(
        session,
        None,
        10,
        None,
        True,
        "creation_date",
        "descending",
        {},
        {},
        raw_json=True,
    )
    assert not st_f_raw.is_error
    assert raw_feed is not None
    raw_articles_list = raw_feed["articles"]
    assert isinstance(raw_articles_list, list)
    assert raw_articles_list[0]["article_preview"] == expected_preview_raw


def test_validate_raw_json_object_and_array_bytes_edge_cases() -> None:
    # Глубина 64 (MAX_JSON_DEPTH) и строки с "NaN"/"Infinity" и экранированием.
    depth64 = '{"a":' * 63 + "{}" + "}" * 63
    assert validate_raw_json_object_bytes(
        depth64, field_name="article_preview"
    ) == depth64.encode("utf-8")
    escaped_ok = r'{"a": "\\\"NaN\\\"", "b": "BioShock Infinity", "c": "\\"}'
    assert validate_raw_json_object_bytes(
        escaped_ok, field_name="article_preview"
    ) == escaped_ok.encode("utf-8")

    array_ok = r'[{"type": "text", "content": "BioShock Infinity \\\"NaN\\\""}]'
    assert validate_raw_json_array_bytes(array_ok, field_name="body") == (
        array_ok.encode("utf-8")
    )

    # Нестроковые значения -> TypeError.
    non_str_values: tuple[object, ...] = (None, 123, {"a": 1}, [])
    for non_str in non_str_values:
        with pytest.raises(TypeError, match="must be a serialized JSON string"):
            validate_raw_json_object_bytes(non_str, field_name="article_preview")
        with pytest.raises(TypeError, match="must be a serialized JSON string"):
            validate_raw_json_array_bytes(non_str, field_name="body")

    # Повреждённые значения, не-объекты, управляющие символы, суррогаты и голый NaN.
    for invalid_raw in (
        '{"a": "x\x00y"}',
        '{"a": "x\ny"}',
        r'{"bad": "\uD800"}',
        r'{"a": "\\", "b": NaN}',
        r'{"a": "NaN", "b": [1, -Infinity]}',
        "true",
    ):
        with pytest.raises(ValueError):
            validate_raw_json_object_bytes(invalid_raw, field_name="article_preview")

    for invalid_array in (
        '{"not": "array"}',
        "[1, 2, 3]",
        '[{"a": NaN}]',
        '[{"a": 1}] trailing',
        '[{"a": "x\ny"}]',
    ):
        with pytest.raises(ValueError):
            validate_raw_json_array_bytes(invalid_array, field_name="body")


def test_response_builders_keep_strict_pydantic_metadata_validation(
    session: Session,
    add_user: Callable[[str], str],
) -> None:
    from pydantic import ValidationError

    add_user("strict_author")
    article_id = article.post(
        session,
        "Strict",
        [{"type": "text", "content": "ok"}],
        "strict_author",
        {"text": "ok", "image": ""},
    )
    st_a, raw_article = backend.get_article(session, article_id, None, raw_json=True)
    assert not st_a.is_error and raw_article is not None
    with pytest.raises(ValidationError):
        _articles_item_route._build_article_item_response(
            {**raw_article, "unexpected_field": 1}
        )

    st_f, raw_feed = backend.feed_get(
        session,
        None,
        10,
        None,
        True,
        "creation_date",
        "descending",
        {},
        {},
        raw_json=True,
    )
    assert not st_f.is_error and raw_feed is not None
    raw_articles = raw_feed["articles"]
    assert isinstance(raw_articles, list)
    with pytest.raises(ValidationError):
        _articles_route._build_feed_response(
            {**raw_feed, "unexpected_envelope_field": True}
        )
    with pytest.raises(ValidationError):
        _articles_route._build_feed_response(
            {**raw_feed, "articles": [{**raw_articles[0], "unexpected_item_field": 1}]}
        )
