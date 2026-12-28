"""
Сводные e2e-тесты общих правил валидации входа (`REQ-SYS-005`, `REQ-AUTH-009`,
`decisions/0007`, `decisions/0011`, `decisions/0031`):
- защитный потолок `AUTH_FIELD_MAX_LENGTH` (1024) для полей аутентификации;
- границы INT32/INT64 в path, query, `parent` и `cursor`, запрет NUL в `<username>`;
- строгий канонический ASCII-парсинг целых чисел в query и `<int:*>` path;
- запрет крайних пробельных/невидимых символов в тегах и JSON Pointer с индексом.
"""

from __future__ import annotations

import base64
import json

import requests

from app.api.schemas.base import AUTH_FIELD_MAX_LENGTH
from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    STRUCTURE_ERROR,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
    assert_error,
    assert_ok,
    auth_headers,
)

_INT32_MAX = 2**31 - 1
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_FULLWIDTH_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")
_EDGE_WHITESPACE_TAGS = (" RPG", "RPG ", "RPG\u00a0", "RPG\u200b", "\u3164RPG")
_NON_CANONICAL_INT_QUERY = (
    "1_0",
    "%2010%20",
    "%0910%0a",
    "10%0a",
    "%2B10",
    "0010",
    "-0",
    "%D9%A1%D9%A0",
    "%EF%BC%91%EF%BC%90",
)


def _encode_raw_cursor(payload: dict[str, object]) -> str:
    return (
        base64.urlsafe_b64encode(json.dumps(payload).encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )


def test_auth_max_length_and_username_nul_byte(add_user: AddUserFixture) -> None:
    """REQ-AUTH-009, REQ-SYS-005: поля auth/пароля ограничены 1024 символами,
    а `%00` в `<username>` отклоняется с 422 без попадания в SQL/ответ.
    """
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    oversized = "a" * (AUTH_FIELD_MAX_LENGTH + 1)
    expected_detail = f"must be at most {AUTH_FIELD_MAX_LENGTH} characters"

    cases: tuple[
        tuple[str, str, dict[str, object], dict[str, str] | None, str], ...
    ] = (
        (
            "post",
            "/auth/login",
            {"username": oversized, "password": "s"},
            None,
            "username",
        ),
        ("post", "/auth/login", {"email": oversized, "password": "s"}, None, "email"),
        (
            "post",
            "/auth/login",
            {"username": "alice", "password": oversized},
            None,
            "password",
        ),
        ("post", "/auth/refresh", {"refresh_token": oversized}, None, "refresh_token"),
        (
            "post",
            "/auth/logout",
            {"refresh_token": oversized},
            headers,
            "refresh_token",
        ),
        ("delete", "/users/me", {"password": oversized}, headers, "password"),
        (
            "put",
            "/users/me/email",
            {"password": oversized, "email": "a@b.co"},
            headers,
            "password",
        ),
        (
            "put",
            "/users/me/password",
            {"previous_password": oversized, "new_password": "newpassword123"},
            headers,
            "previous_password",
        ),
    )
    for method, endpoint, payload, req_headers, field_name in cases:
        answer = requests.request(
            method,
            LOCALHOST + endpoint,
            json=payload,
            headers=req_headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(
            answer,
            "validation",
            STRUCTURE_ERROR,
            errors=[{"pointer": f"/{field_name}", "detail": expected_detail}],
        )

    # Граничное значение (ровно 1024) проходит валидацию и доходит до проверки (401).
    boundary = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": "nobody", "password": "a" * AUTH_FIELD_MAX_LENGTH},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(boundary, "invalid-credentials", "Incorrect login or password")

    # NUL-байт в <username> отклоняется с 422.
    for method in ("PUT", "DELETE"):
        for suffix in ("subscription", "blacklist"):
            resp = requests.request(
                method,
                f"{LOCALHOST}/users/abc%00def/{suffix}",
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(
                resp,
                "validation",
                STRUCTURE_ERROR,
                errors=[
                    {"pointer": "/username", "detail": "must be valid Unicode text"}
                ],
            )
            assert "\x00" not in resp.text and "\\u0000" not in resp.text


def test_int_bounds_and_canonical_parsing_in_path_query_cursor_and_parent(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    """REQ-SYS-005: INT32/INT64 границы, канонический ASCII-парсинг и 404/422."""
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    reader_headers = auth_headers(reader_token)

    # Переполнение > INT32_MAX, ведущие нули и не-ASCII цифры -> 404 about:blank.
    huge = 10**310
    art_ar = str(article_id).translate(_ARABIC_DIGITS)
    art_fw = str(article_id).translate(_FULLWIDTH_DIGITS)
    cmt_ar = str(comment_id).translate(_ARABIC_DIGITS)
    for method, path, params, body in (
        ("GET", f"/articles/{_INT32_MAX + 1}", None, None),
        ("GET", f"/articles/{huge}", None, None),
        ("GET", f"/articles/{huge}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/articles/{huge}/like", None, None),
        ("POST", f"/articles/{huge}/comments", None, {"text": "hi", "parent": -1}),
        ("GET", f"/comments/{_INT32_MAX + 1}", None, None),
        ("GET", f"/comments/{huge}", None, None),
        ("GET", f"/articles/{art_ar}", None, None),
        ("GET", f"/articles/{art_fw}", None, None),
        ("GET", f"/articles/00{article_id}", None, None),
        ("GET", f"/articles/0{article_id}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/articles/0{article_id}/like", None, None),
        ("DELETE", f"/articles/{art_ar}/dislike", None, None),
        (
            "POST",
            f"/articles/0{article_id}/comments",
            None,
            {"text": "hi", "parent": -1},
        ),
        ("GET", f"/comments/{cmt_ar}", None, None),
        ("GET", f"/comments/00{comment_id}", None, None),
        ("GET", f"/comments/0{comment_id}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/comments/0{comment_id}/like", None, None),
        ("DELETE", f"/comments/0{comment_id}/like", None, None),
        ("PUT", f"/comments/{cmt_ar}/dislike", None, None),
    ):
        resp = requests.request(
            method,
            LOCALHOST + path,
            params=params,
            json=body,
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert resp.status_code == 404, (method, path, resp.text)
        assert resp.headers["Content-Type"] == "application/problem+json"
        assert resp.json()["type"] == "about:blank"

    # Валидные канонические ID и /articles/0 (доменный 404 not-found).
    assert_ok(
        requests.get(f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S)
    )
    assert_ok(
        requests.get(f"{LOCALHOST}/comments/{comment_id}", timeout=REQUEST_TIMEOUT_S)
    )
    assert_error(
        requests.get(f"{LOCALHOST}/articles/0", timeout=REQUEST_TIMEOUT_S),
        "not-found",
        "Cannot find article with id: 0",
    )

    # Переполнение INT64 и неканонический int в query-параметрах лент -> 422.
    for field in ("lower_date", "upper_date", "lower_rating", "upper_rating"):
        for bad_val, detail in (
            (10**310, f"must be at most {_INT64_MAX}"),
            (-(10**310), f"must be at least {_INT64_MIN}"),
        ):
            assert_error(
                requests.get(
                    LOCALHOST + "/articles/new",
                    params={field: str(bad_val)},
                    timeout=REQUEST_TIMEOUT_S,
                ),
                "validation",
                STRUCTURE_ERROR,
                errors=[{"pointer": f"/{field}", "detail": detail}],
            )

    for field in ("limit", "lower_date", "upper_date", "lower_rating", "upper_rating"):
        for encoded in _NON_CANONICAL_INT_QUERY:
            assert_error(
                requests.get(
                    f"{LOCALHOST}/articles/new?{field}={encoded}",
                    timeout=REQUEST_TIMEOUT_S,
                ),
                "validation",
                STRUCTURE_ERROR,
                errors=[{"pointer": f"/{field}", "detail": "must be int"}],
            )

    # Границы INT64 и отрицательные/нулевые канонические query принимаются.
    assert_ok(
        requests.get(
            f"{LOCALHOST}/articles/new?limit=10&lower_rating=-5&upper_rating=0"
            f"&lower_date=0&upper_date={_INT64_MAX}",
            timeout=REQUEST_TIMEOUT_S,
        )
    )

    # Переполнение cursor -> 422 invalid cursor.
    for endpoint, bad_payload in (
        ("/articles/new", {"f": "new", "v": 100, "id": _INT32_MAX + 1}),
        ("/articles/new", {"f": "new", "v": 10**60, "id": 1}),
        ("/articles/new", {"f": "new", "v": -(10**60), "id": 1}),
        (
            "/articles/popular",
            {"f": "popular", "p": "week", "w": 10**60, "v": 0, "id": 1},
        ),
    ):
        assert_error(
            requests.get(
                LOCALHOST + endpoint,
                params={"cursor": _encode_raw_cursor(bad_payload)},
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            STRUCTURE_ERROR,
            errors=[{"pointer": "/cursor", "detail": "invalid cursor"}],
        )

    # Переполнение parent в POST /articles/{id}/comments -> 422.
    for bad_parent, detail in (
        (-2, "must be at least -1"),
        (-(10**310), "must be at least -1"),
        (_INT32_MAX + 1, f"must be at most {_INT32_MAX}"),
        (10**310, f"must be at most {_INT32_MAX}"),
    ):
        assert_error(
            requests.post(
                f"{LOCALHOST}/articles/{article_id}/comments",
                json={"text": "comment", "parent": bad_parent},
                headers=auth_headers(author_token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            STRUCTURE_ERROR,
            errors=[{"pointer": "/parent", "detail": detail}],
        )


def test_tag_edge_whitespace_rejected_and_blacklist_not_bypassed(
    add_user: AddUserFixture,
) -> None:
    """REQ-SYS-005, REQ-USR-008, REQ-ART-005, decisions/0031: крайние пробелы/невидимые
    символы отклоняются с 422 и индексом `/tags/<idx>`, внутренние пробелы разрешены.
    """
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/blacklist",
            params={"tag": "RPG"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    for bad_tags, idx in (
        (["RPG", "RPG "], 1),
        (["RPG "], 0),
        ([" RPG"], 0),
        (["RPG\u200b"], 0),
        (["\u3164RPG"], 0),
    ):
        assert_error(
            requests.post(
                LOCALHOST + "/articles",
                json={
                    "title": "Whitespace tag test",
                    "body": [{"type": "text", "content": "content"}],
                    "preview_text": "preview",
                    "tags": bad_tags,
                },
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            STRUCTURE_ERROR,
            errors=[
                {
                    "pointer": f"/tags/{idx}",
                    "detail": "items must not have leading or trailing whitespace",
                }
            ],
        )

    for endpoint in ("/tags/subscription", "/tags/blacklist"):
        for method in (requests.put, requests.delete):
            for bad_tag in _EDGE_WHITESPACE_TAGS:
                assert_error(
                    method(
                        LOCALHOST + endpoint,
                        params={"tag": bad_tag},
                        headers=headers,
                        timeout=REQUEST_TIMEOUT_S,
                    ),
                    "validation",
                    STRUCTURE_ERROR,
                    errors=[
                        {
                            "pointer": "/tag",
                            "detail": "must not have leading or trailing whitespace",
                        }
                    ],
                )

    # Внутренний пробел ("Action RPG") разрешён, а заблокированный "RPG" скрыт в ленте.
    ok_art = requests.post(
        LOCALHOST + "/articles",
        json={
            "title": "Action RPG review",
            "body": [{"type": "text", "content": "content"}],
            "preview_text": "preview",
            "tags": ["Action RPG"],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_art, 201)
    blk_art = requests.post(
        LOCALHOST + "/articles",
        json={
            "title": "Blocked RPG",
            "body": [{"type": "text", "content": "content"}],
            "preview_text": "preview",
            "tags": ["RPG"],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(blk_art, 201)
    feed = requests.get(
        LOCALHOST + "/articles/new",
        params={"include_tags": "Action RPG"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(feed, 200)
    ids = [item["id"] for item in feed.json()["articles"]]
    assert ok_art.json()["article_id"] in ids
    assert blk_art.json()["article_id"] not in ids

    for feed_ep in ("/articles/popular", "/articles/new", "/articles/personal"):
        for param in ("include_tags", "exclude_tags"):
            for bad_tag in _EDGE_WHITESPACE_TAGS:
                assert_error(
                    requests.get(
                        LOCALHOST + feed_ep,
                        params={param: bad_tag},
                        headers=headers,
                        timeout=REQUEST_TIMEOUT_S,
                    ),
                    "validation",
                    STRUCTURE_ERROR,
                    errors=[
                        {
                            "pointer": f"/{param}/0",
                            "detail": (
                                "items must not have leading or trailing whitespace"
                            ),
                        }
                    ],
                )
