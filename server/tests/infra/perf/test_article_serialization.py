"""
Тесты однократной JSON-сериализации и чтения без повторного `json.loads`/`json.dumps`
для `body` и `article_preview` (`POST /articles`, `GET /articles/{id}`, ленты, `/data`):
бюджет времени/памяти для 64×2048 и 50 превью, 500 на битом JSON в БД и строгая
валидация сырых JSON-байтов.
Спецификация: `REQ-ART-001`, `REQ-ART-003`, `REQ-ART-006`, `decisions/0032`.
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

from pydantic import ValidationError
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from src import backend
from src.api import shared, validation
from src.api.routes import (
    articles as _articles_route,
    articles_data as _articles_data_route,
    articles_item as _articles_item_route,
)
from src.api.schemas.articles import ARTICLE_DATA_FIELDS, ArticlesPostRequest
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

_ = (_articles_route, _articles_item_route, _articles_data_route)


def _profile_json_calls(
    action: Callable[[], object],
    *,
    tracked_strings: set[str] | None = None,
    tracked_values: dict[str, object] | None = None,
) -> tuple[int, dict[str, int]]:
    """Считает вызовы `json.loads` для `tracked_strings` и `json.dumps` для
    `tracked_values` через `sys.setprofile` без моков.
    """
    loads_count = 0
    tracked_vals = tracked_values or {}
    dumps_counts = {k: 0 for k in tracked_vals}
    loads_code = json.loads.__code__
    dumps_code = json.dumps.__code__

    def _profiler(frame: FrameType, event: str, _arg: object) -> None:
        nonlocal loads_count
        if event != "call":
            return
        code = frame.f_code
        if code is loads_code and tracked_strings:
            raw = frame.f_locals.get("s")
            if isinstance(raw, str) and raw in tracked_strings:
                loads_count += 1
        elif code is dumps_code and tracked_vals:
            obj = frame.f_locals.get("obj")
            candidates: list[object] = [obj]
            if isinstance(obj, dict):
                candidates.extend(obj.values())
                arts = obj.get("articles")
                if isinstance(arts, list):
                    candidates.extend(
                        i["article_preview"]
                        for i in arts
                        if isinstance(i, dict) and "article_preview" in i
                    )
            for name, expected in tracked_vals.items():
                if any(c == expected for c in candidates):
                    dumps_counts[name] += 1

    prev = sys.getprofile()
    sys.setprofile(_profiler)
    try:
        action()
    finally:
        sys.setprofile(prev)
    return loads_count, dumps_counts


def test_post_article_serializes_body_and_preview_once(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("ser_author"))
    with Session(db_engine) as s:
        access_token = auth.create_access_token(s, "ser_author")
        s.commit()

    body_data: list[dict[str, str]] = [
        {"type": "heading", "content": "Большая статья про игры"},
        {"type": "text", "content": "Первый абзац"},
    ]
    preview_data = {"text": "Анонс", "image": "https://cdn.example.com/cover.png"}
    payload = json.dumps(
        {
            "title": "Тест сериализации",
            "body": body_data,
            "preview_text": preview_data["text"],
            "preview_image": preview_data["image"],
            "tags": ["indie"],
        },
        ensure_ascii=False,
    )

    # parse_body и POST /articles сериализуют body и preview ровно по 1 разу.
    def _parse() -> None:
        with shared.app.test_request_context(
            data=payload, content_type="application/json"
        ):
            parsed, err = validation.parse_body(ArticlesPostRequest)
            assert err is None and parsed is not None

    _, c_parse = _profile_json_calls(
        _parse, tracked_values={"body": body_data, "preview": preview_data}
    )
    assert c_parse == {"body": 1, "preview": 1}

    client = shared.app.test_client()
    responses = []

    def _post() -> None:
        responses.append(
            client.post(
                "/articles",
                data=payload,
                content_type="application/json",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        )

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        _, c_post = _profile_json_calls(
            _post, tracked_values={"body": body_data, "preview": preview_data}
        )
    assert c_post == {"body": 1, "preview": 1}
    assert responses[0].status_code == 201

    # Невалидный preview_text не сериализует body; пустой body/суррогаты/NUL дают 422.
    bad_payload = json.dumps(
        {
            "title": "T",
            "body": body_data,
            "preview_text": "я" * (ARTICLE_PREVIEW_TEXT_MAX_LENGTH + 1),
        },
        ensure_ascii=False,
    )

    def _parse_bad() -> None:
        with shared.app.test_request_context(
            data=bad_payload, content_type="application/json"
        ):
            parsed, err = validation.parse_body(ArticlesPostRequest)
            assert parsed is None and err is not None and err.status_code == 422

    _, c_bad = _profile_json_calls(_parse_bad, tracked_values={"body": body_data})
    assert c_bad == {"body": 0}

    for raw_bad, pointer, detail in (
        (
            '{"title": "T", "body": [], "preview_text": "ok"}',
            "/body",
            "must contain at least 1 item",
        ),
        (
            '{"title": "T", "body": [{"type": "text", "content": "\\ud800"}], '
            '"preview_text": "ok"}',
            "/body",
            "must be valid Unicode text",
        ),
        (
            '{"title": "T", "body": [{"type": "text", "content": "ok"}], '
            '"preview_text": "a\\u0000b"}',
            "/preview_text",
            "must be valid Unicode text",
        ),
    ):
        with shared.app.test_request_context(
            data=raw_bad, content_type="application/json"
        ):
            _, err = validation.parse_body(ArticlesPostRequest)
        assert err is not None and err.status_code == 422
        assert err.get_json(force=True)["errors"] == [
            {"pointer": pointer, "detail": detail}
        ]


def test_get_article_and_feed_avoid_reserialization_and_meet_budgets(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("read_author"), user_row("read_viewer"))
    body_data = [
        {"type": "text", "content": 'Обзор "BioShock Infinity" и \\"NaN\\" \\\\'},
        {"type": "rating", "content": "10/10"},
    ]
    preview_data = {"text": "Короткое превью", "image": "https://cdn.example.com/c.png"}

    # 1. Обычная статья + проверка нулевого json.loads/json.dumps на чтении.
    with Session(db_engine) as s:
        aid = article.post(s, "Заголовок", body_data, "read_author", preview_data)
        assert not article.add_tags(s, ["rpg"], aid).is_error
        assert not article.like(s, aid, "read_viewer").is_error
        st_c, cid = comment.add(s, aid, -1, "Ок", "read_viewer")
        assert not st_c.is_error and cid is not None
        token = auth.create_access_token(s, "read_viewer")
        row = s.query(scheme.Article).where(scheme.Article.id == aid).one()
        body_raw, preview_raw = row.body, row.article_preview
        s.commit()

    client = shared.app.test_client()
    got = []
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        loads_c, dumps_c = _profile_json_calls(
            lambda: got.append(
                client.get(
                    f"/articles/{aid}", headers={"Authorization": f"Bearer {token}"}
                )
            ),
            tracked_strings={body_raw, preview_raw},
            tracked_values={"body": body_data, "preview": preview_data},
        )
    assert loads_c == 0 and dumps_c == {"body": 0, "preview": 0}
    parsed = json.loads(got[0].get_data(as_text=True))["article"]
    assert parsed["body"] == body_data and parsed["article_preview"] == preview_data

    # 2. Предельная статья 64×2048: сборка ответа ≤ 50 мс и пик памяти ≤ 3× размера.
    blocks = [
        {
            "type": "text",
            "content": f"#{i:02d}" + ("🐸" * (ARTICLE_BLOCK_CONTENT_MAX_LENGTH - 3)),
        }
        for i in range(ARTICLE_BODY_MAX_BLOCKS)
    ]
    big_raw = json.dumps(blocks, ensure_ascii=False, allow_nan=False)
    big_bytes = len(big_raw.encode("utf-8"))
    assert big_bytes > 500_000
    with Session(db_engine) as s:
        big_id = article.post(
            s,
            "Лонгрид",
            article.SerializedJson(big_raw),
            "read_author",
            article.SerializedJson('{"text":"ok","image":""}'),
        )
        s.commit()
    with Session(db_engine) as s:
        st, loaded = backend.get_article(s, big_id, None, raw_json=True)
        assert not st.is_error and loaded is not None
    _ = _articles_item_route._build_article_item_response(loaded)
    gc.collect()
    t0 = time.perf_counter()
    assert _articles_item_route._build_article_item_response(loaded).status_code == 200
    assert (time.perf_counter() - t0) * 1000.0 <= 50.0
    gc.collect()
    tracemalloc.start()
    assert _articles_item_route._build_article_item_response(loaded).status_code == 200
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak <= 3 * big_bytes

    # 3. Лента из 50 максимальных превью: 0 ресериализаций и сборка ≤ 50 мс.
    url_pref = "https://cdn.example.com/c/"
    tracked_str: set[str] = set()
    tracked_map: dict[str, object] = {}
    with Session(db_engine) as s:
        for i in range(50):
            p_obj = {
                "text": f"#{i:02d} " + ("п" * (ARTICLE_PREVIEW_TEXT_MAX_LENGTH - 4)),
                "image": url_pref
                + f"{i:02d}-"
                + ("a" * (ARTICLE_PREVIEW_IMAGE_MAX_LENGTH - len(url_pref) - 3)),
            }
            p_raw = json.dumps(p_obj, ensure_ascii=False, allow_nan=False)
            article.post(
                s,
                f"F{i}",
                article.SerializedJson('[{"type":"text","content":"ok"}]'),
                "read_author",
                article.SerializedJson(p_raw),
            )
            tracked_str.add(p_raw)
            if i < 2:
                tracked_map[f"p{i}"] = p_obj
        s.commit()

    feed_res = []
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        fl, fd = _profile_json_calls(
            lambda: feed_res.append(client.get("/articles/new?limit=50")),
            tracked_strings=tracked_str,
            tracked_values=tracked_map,
        )
    assert fl == 0 and all(v == 0 for v in fd.values())
    assert len(json.loads(feed_res[0].get_data(as_text=True))["articles"]) == 50

    with Session(db_engine) as s:
        st_f, loaded_f = backend.feed_get(
            s, None, 50, None, "new", {}, {}, raw_json=True
        )
        assert not st_f.is_error and loaded_f is not None
    _ = _articles_route.build_feed_response(loaded_f)
    gc.collect()
    t0 = time.perf_counter()
    assert _articles_route.build_feed_response(loaded_f).status_code == 200
    assert (time.perf_counter() - t0) * 1000.0 <= 50.0


def test_corrupted_json_in_db_data_endpoint_and_raw_validators(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("corrupt_author"))
    with Session(db_engine) as s:
        aid = article.post(
            s,
            "S",
            article.SerializedJson('[{"type": "text", "content": "ok"}]'),
            "corrupt_author",
            article.SerializedJson('{"text": "ok", "image": ""}'),
        )
        s.commit()

    client = shared.app.test_client()
    # /data отвергает body/preview и отдаёт все разрешённые поля.
    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        for bad in ("preview", "article_preview", "body"):
            assert (
                client.get(f"/articles/{aid}/data?requested_data={bad}").status_code
                == 422
            )
        q = "&".join(f"requested_data={f}" for f in ARTICLE_DATA_FIELDS)
        ok = client.get(f"/articles/{aid}/data?{q}")
        assert ok.status_code == 200 and set(ok.get_json(force=True)) == set(
            ARTICLE_DATA_FIELDS
        )

    # Все 10 видов битого JSON в body и article_preview дают 500 за один setup схемы.
    for corrupted in (
        "{broken",
        '{"ok": 1} trailing',
        "[1, 2, 3]",
        '"str"',
        "123",
        "null",
        "",
        '{"score": NaN}',
        '{"score": Infinity}',
        '{"score": -Infinity}',
    ):
        with Session(db_engine) as s:
            s.query(scheme.Article).where(scheme.Article.id == aid).update(
                {
                    scheme.Article.body: corrupted,
                    scheme.Article.article_preview: '{"text":"ok","image":""}',
                }
            )
            s.commit()
        with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
            r_body = client.get(f"/articles/{aid}")
        assert r_body.status_code == 500
        assert r_body.get_json(force=True)["type"] == "/errors/internal-error"

        with Session(db_engine) as s:
            s.query(scheme.Article).where(scheme.Article.id == aid).update(
                {
                    scheme.Article.body: '[{"type":"text","content":"ok"}]',
                    scheme.Article.article_preview: corrupted,
                }
            )
            s.commit()
        with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
            for r in (
                client.get(f"/articles/{aid}"),
                client.get("/articles/new?limit=10"),
            ):
                assert r.status_code == 500
                assert r.get_json(force=True)["type"] == "/errors/internal-error"

    # Прямые проверки валидаторов сырого JSON и строгих билдеров ответов.
    depth64 = '{"a":' * 63 + "{}" + "}" * 63
    assert (
        validate_raw_json_object_bytes(depth64, field_name="article_preview")
        == depth64.encode()
    )
    assert validate_raw_json_array_bytes(
        '[{"type":"text","content":"NaN"}]', field_name="body"
    )
    non_str_samples: tuple[object, ...] = (None, 123, {}, [])
    for non_str in non_str_samples:
        with pytest.raises(TypeError):
            validate_raw_json_object_bytes(non_str, field_name="article_preview")
        with pytest.raises(TypeError):
            validate_raw_json_array_bytes(non_str, field_name="body")
    for bad_obj in ('{"a":"x\x00y"}', '{"a":"x\ny"}', r'{"a":NaN}', "true"):
        with pytest.raises(ValueError):
            validate_raw_json_object_bytes(bad_obj, field_name="article_preview")
    for bad_arr in ('{"a":1}', "[1]", '[{"a":NaN}]', '[{"a":1}] trailing'):
        with pytest.raises(ValueError):
            validate_raw_json_array_bytes(bad_arr, field_name="body")


def test_python_compat_and_strict_response_builders(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("compat_author")
    blocks = [{"type": "text", "content": "compat"}]
    preview = {"text": "compat preview", "image": ""}
    st_p, aid = backend.post_article(
        session, "compat_author", "T", blocks, preview, ["t"]
    )
    assert not st_p.is_error and aid is not None

    st_a, loaded = backend.get_article(session, aid, None)
    assert not st_a.is_error and loaded is not None
    assert loaded["body"] == blocks and loaded["article_preview"] == preview

    st_raw, raw_art = backend.get_article(session, aid, None, raw_json=True)
    assert not st_raw.is_error and raw_art is not None
    with pytest.raises(ValidationError):
        _articles_item_route._build_article_item_response({**raw_art, "extra": 1})

    st_f, raw_feed = backend.feed_get(
        session, None, 10, None, "new", {}, {}, raw_json=True
    )
    assert not st_f.is_error and raw_feed is not None
    with pytest.raises(ValidationError):
        _articles_route.build_feed_response({**raw_feed, "extra": True})
