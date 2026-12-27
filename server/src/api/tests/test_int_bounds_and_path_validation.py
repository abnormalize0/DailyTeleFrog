"""
Unit-тесты целочисленных границ в API-схемах, `decode_cursor`, `<int:*>` path-параметрах
и запрета NUL-байта в path-параметре `<username>` (задача 0095).
"""

from __future__ import annotations

import base64
import importlib
import json

import pytest

from src.api import openapi, schemas, shared, validation
from src.db import article_feed

importlib.import_module("src.api.api")

_INT32_MAX = 2**31 - 1
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


def _encode_raw_cursor(payload: dict[str, object]) -> str:
    """Кодирует произвольный JSON-словарь в base64url-курсор без `=`."""
    return (
        base64.urlsafe_b64encode(json.dumps(payload).encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )


@pytest.mark.parametrize(
    "field_name",
    ("lower_date", "upper_date", "lower_rating", "upper_rating"),
)
@pytest.mark.parametrize(
    ("bad_value", "expected_detail"),
    (
        (_INT64_MIN - 1, f"must be at least {_INT64_MIN}"),
        (-(10**310), f"must be at least {_INT64_MIN}"),
        (_INT64_MAX + 1, f"must be at most {_INT64_MAX}"),
        (10**310, f"must be at most {_INT64_MAX}"),
    ),
)
def test_articles_get_query_rejects_int64_overflow(
    field_name: str,
    bad_value: int,
    expected_detail: str,
) -> None:
    """Фильтры дат и рейтинга в лентах статей отвергают значения вне INT64."""
    parsed, errors = validation.validate_model(
        schemas.ArticlesNewGetQuery, {field_name: bad_value}
    )

    assert parsed is None
    assert errors == [{"pointer": f"/{field_name}", "detail": expected_detail}]


@pytest.mark.parametrize(
    "field_name",
    ("lower_date", "upper_date", "lower_rating", "upper_rating"),
)
@pytest.mark.parametrize("boundary_value", (_INT64_MIN, 0, _INT64_MAX))
def test_articles_get_query_accepts_int64_boundaries(
    field_name: str,
    boundary_value: int,
) -> None:
    """Граничные значения INT64 допустимы в фильтрах лент статей."""
    parsed, errors = validation.validate_model(
        schemas.ArticlesNewGetQuery, {field_name: boundary_value}
    )

    assert errors == []
    assert parsed is not None
    assert getattr(parsed, field_name) == boundary_value


@pytest.mark.parametrize(
    ("bad_parent", "expected_detail"),
    (
        (-2, "must be at least -1"),
        (-(10**310), "must be at least -1"),
        (_INT32_MAX + 1, f"must be at most {_INT32_MAX}"),
        (10**310, f"must be at most {_INT32_MAX}"),
    ),
)
def test_articles_comments_post_rejects_parent_out_of_bounds(
    bad_parent: int,
    expected_detail: str,
) -> None:
    """`parent` в `POST /articles/{id}/comments` ограничен `-1 .. INT32_MAX`."""
    parsed, errors = validation.validate_model(
        schemas.ArticlesCommentsPostRequest,
        {"text": "hello", "parent": bad_parent},
    )

    assert parsed is None
    assert errors == [{"pointer": "/parent", "detail": expected_detail}]


@pytest.mark.parametrize("valid_parent", (-1, 1, _INT32_MAX))
def test_articles_comments_post_accepts_parent_boundaries(valid_parent: int) -> None:
    """Граничные значения `parent` (`-1` и `INT32_MAX`) проходят валидацию схемы."""
    parsed, errors = validation.validate_model(
        schemas.ArticlesCommentsPostRequest,
        {"text": "hello", "parent": valid_parent},
    )

    assert errors == []
    assert parsed is not None
    assert parsed.parent == valid_parent


@pytest.mark.parametrize(
    "bad_payload",
    (
        {"f": "new", "v": 100, "id": _INT32_MAX + 1},
        {"f": "new", "v": 100, "id": 10**310},
        {"f": "new", "v": _INT64_MAX + 1, "id": 1},
        {"f": "new", "v": _INT64_MIN - 1, "id": 1},
        {"f": "popular", "p": "week", "w": 100, "v": 10**310, "id": 1},
        {"f": "popular", "p": "week", "w": 100, "v": -(10**310), "id": 1},
        {"f": "popular", "p": "week", "w": _INT64_MAX + 1, "v": 0, "id": 1},
        {"f": "popular", "p": "week", "w": _INT64_MIN - 1, "v": 0, "id": 1},
    ),
)
def test_decode_cursor_rejects_out_of_bounds_integers(
    bad_payload: dict[str, object],
) -> None:
    """`decode_cursor` отклоняет `id` > INT32_MAX и `v`/`w` вне INT64."""
    raw = _encode_raw_cursor(bad_payload)
    feed: article_feed.FeedKind = "popular" if bad_payload["f"] == "popular" else "new"
    period: article_feed.PopularPeriod | None = "week" if feed == "popular" else None

    with pytest.raises(ValueError, match="invalid cursor"):
        article_feed.decode_cursor(raw, feed, period)


@pytest.mark.parametrize(
    ("sort_val", "article_id"),
    (
        (_INT64_MIN, 1),
        (_INT64_MAX, _INT32_MAX),
    ),
)
def test_decode_cursor_accepts_int_boundaries(sort_val: int, article_id: int) -> None:
    """`decode_cursor` принимает точные границы INT64 (`v`, `w`) и INT32 (`id`)."""
    new_cursor = article_feed.FeedCursor(
        feed="new",
        sort_value=sort_val,
        article_id=article_id,
    )
    assert article_feed.decode_cursor(
        article_feed.encode_cursor(new_cursor), "new"
    ) == (new_cursor)

    pop_cursor = article_feed.FeedCursor(
        feed="popular",
        period="week",
        window_start=sort_val,
        sort_value=sort_val,
        article_id=article_id,
    )
    assert (
        article_feed.decode_cursor(
            article_feed.encode_cursor(pop_cursor), "popular", "week"
        )
        == pop_cursor
    )


@pytest.mark.parametrize(
    "path",
    (
        f"/articles/{_INT32_MAX + 1}",
        f"/articles/{10**30}",
        f"/articles/{10**310}",
        "/articles/" + "9" * 5000,
        f"/comments/{_INT32_MAX + 1}",
        f"/comments/{10**310}",
    ),
)
def test_int_path_converter_rejects_values_above_int32_max(path: str) -> None:
    """`<int:*>` в URL отсекает числа больше `INT32_MAX` с 404 до входа в хендлер."""
    client = shared.app.test_client()

    response = client.get(path)

    assert response.status_code == 404
    assert response.content_type == "application/problem+json"
    body = response.get_json()
    assert isinstance(body, dict)
    assert body["type"] == "about:blank"
    assert body["status"] == 404


@pytest.mark.parametrize(
    ("method", "path"),
    (
        ("PUT", "/users/abc%00def/subscription"),
        ("DELETE", "/users/abc%00def/subscription"),
        ("PUT", "/users/abc%00def/blacklist"),
        ("DELETE", "/users/abc%00def/blacklist"),
    ),
)
def test_username_path_rejects_nul_byte_before_db(method: str, path: str) -> None:
    """`<username>` с `%00` отклоняется с 422 до обращения к БД и без эха NUL."""
    client = shared.app.test_client()

    response = client.open(path, method=method)

    assert response.status_code == 422
    assert response.content_type == "application/problem+json"
    body = response.get_json()
    assert isinstance(body, dict)
    assert body["type"] == "/errors/validation"
    assert body["detail"] == "Wrong request parameters structure"
    assert body["errors"] == [
        {"pointer": "/username", "detail": "must be valid Unicode text"}
    ]
    assert "\x00" not in response.get_data(as_text=True)
    assert "\\u0000" not in response.get_data(as_text=True)


def test_openapi_exposes_int_bounds() -> None:
    """OpenAPI отражает границы INT64/INT32 в query, body и path-параметрах."""
    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    paths = spec["paths"]
    assert isinstance(paths, dict)
    for feed_path, expected_int64_fields in (
        ("/articles/new", ("lower_date", "upper_date", "lower_rating", "upper_rating")),
        (
            "/articles/personal",
            ("lower_date", "upper_date", "lower_rating", "upper_rating"),
        ),
        ("/articles/popular", ("lower_rating", "upper_rating")),
    ):
        feed_path_item = paths[feed_path]
        assert isinstance(feed_path_item, dict)
        feed_get = feed_path_item["get"]
        assert isinstance(feed_get, dict)
        feed_params = feed_get["parameters"]
        assert isinstance(feed_params, list)
        query_props: dict[str, object] = {}
        for param in feed_params:
            assert isinstance(param, dict)
            if param.get("in") == "query":
                query_props[str(param["name"])] = param["schema"]
        for field_name in expected_int64_fields:
            field_schema = query_props[field_name]
            assert isinstance(field_schema, dict)
            assert field_schema["minimum"] == _INT64_MIN
            assert field_schema["maximum"] == _INT64_MAX

    comment_post = oa_schemas["ArticlesCommentsPostRequest"]
    assert isinstance(comment_post, dict)
    comment_props = comment_post["properties"]
    assert isinstance(comment_props, dict)
    parent_schema = comment_props["parent"]
    assert isinstance(parent_schema, dict)
    assert parent_schema["minimum"] == -1
    assert parent_schema["maximum"] == _INT32_MAX

    article_item = paths["/articles/{article_id}"]
    assert isinstance(article_item, dict)
    article_get = article_item["get"]
    assert isinstance(article_get, dict)
    params = article_get["parameters"]
    assert isinstance(params, list)
    id_param = params[0]
    assert isinstance(id_param, dict)
    assert id_param["schema"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": _INT32_MAX,
    }
