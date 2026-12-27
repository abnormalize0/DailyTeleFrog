"""
E2e-тесты целочисленных границ (защита от MySQL `ERROR 1367` → `500`) и запрета
NUL-байта (`\\x00`) в path-параметре `<username>` (задача 0095).
"""

from __future__ import annotations

import base64
import json

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    AddArticleFixture,
    AddUserFixture,
)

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


def test_int_path_overflow_returns_404_without_500(add_user: AddUserFixture) -> None:
    """Проверка, что числа > INT32_MAX (включая 10**310) в `<int:*>` возвращают 404."""
    _, _, _, _, access_token, _ = add_user()
    huge = 10**310

    cases = (
        ("GET", f"/articles/{_INT32_MAX + 1}", None, None),
        ("GET", f"/articles/{huge}", None, None),
        ("GET", f"/articles/{huge}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/articles/{huge}/like", None, None),
        ("POST", f"/articles/{huge}/comments", None, {"text": "hi", "parent": -1}),
        ("GET", f"/comments/{_INT32_MAX + 1}", None, None),
        ("GET", f"/comments/{huge}", None, None),
    )

    for method, path, params, body in cases:
        answer = requests.request(
            method,
            LOCALHOST + path,
            params=params,
            json=body,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert answer.status_code == 404, (method, path, answer.text)
        assert answer.headers["Content-Type"] == "application/problem+json"
        assert answer.json()["type"] == "about:blank"


def test_articles_feed_rejects_int64_overflow_query_and_cursor() -> None:
    """Проверка, что фильтры и cursor в лентах статей отвергают переполнение с 422."""
    # Проверка, что query-фильтры дат и рейтинга отвергают значения за пределами INT64.
    for field_name in ("lower_date", "upper_date", "lower_rating", "upper_rating"):
        for bad_value, expected_detail in (
            (10**310, f"must be at most {_INT64_MAX}"),
            (-(10**310), f"must be at least {_INT64_MIN}"),
        ):
            answer = requests.get(
                LOCALHOST + "/articles/new",
                params={field_name: str(bad_value)},
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": f"/{field_name}", "detail": expected_detail}
            ]

    # Проверка, что cursor с id > INT32_MAX или v/w вне INT64 отвергается с 422.
    for endpoint, bad_payload in (
        ("/articles/new", {"f": "new", "v": 100, "id": _INT32_MAX + 1}),
        ("/articles/new", {"f": "new", "v": 10**60, "id": 1}),
        ("/articles/new", {"f": "new", "v": -(10**60), "id": 1}),
        (
            "/articles/popular",
            {"f": "popular", "p": "week", "w": 10**60, "v": 0, "id": 1},
        ),
    ):
        raw_cursor = _encode_raw_cursor(bad_payload)
        answer = requests.get(
            LOCALHOST + endpoint,
            params={"cursor": raw_cursor},
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/cursor", "detail": "invalid cursor"}
        ]

    # Проверка, что граничные значения INT64 обрабатываются штатно без ошибок MySQL.
    ok_answer = requests.get(
        LOCALHOST + "/articles/new",
        params={"lower_date": "0", "upper_date": str(_INT64_MAX)},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_answer, 200)


def test_articles_comments_post_rejects_parent_overflow(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    """Проверка, что `parent` в `POST /articles/{id}/comments` в `-1..INT32_MAX`."""
    _, _, _, _, access_token, _ = add_user()
    article_id = add_article(access_token)
    endpoint = f"/articles/{article_id}/comments"

    for bad_parent, expected_detail in (
        (-2, "must be at least -1"),
        (-(10**310), "must be at least -1"),
        (_INT32_MAX + 1, f"must be at most {_INT32_MAX}"),
        (10**310, f"must be at most {_INT32_MAX}"),
    ):
        answer = requests.post(
            LOCALHOST + endpoint,
            json={"text": "comment", "parent": bad_parent},
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/parent", "detail": expected_detail}
        ]


def test_username_path_rejects_nul_byte_in_subscription_and_blacklist(
    add_user: AddUserFixture,
) -> None:
    """Проверка, что `%00` в `<username>` возвращает 422 и не попадает в SQL/ответ."""
    _, _, _, _, access_token, _ = add_user()

    for method in ("PUT", "DELETE"):
        for suffix in ("subscription", "blacklist"):
            answer = requests.request(
                method,
                f"{LOCALHOST}/users/abc%00def/{suffix}",
                headers=auth_headers(access_token),
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": "/username", "detail": "must be valid Unicode text"}
            ]
            assert "\x00" not in answer.text
            assert "\\u0000" not in answer.text
