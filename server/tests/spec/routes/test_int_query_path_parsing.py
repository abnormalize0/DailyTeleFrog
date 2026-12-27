"""
E2e-тесты строгого канонического ASCII-парсинга целых чисел в query-параметрах
(`GET /articles`) и path-параметрах (`<int:article_id>`, `<int:comment_id>`).
Задача 0152 (`AUD-20261221-0456784-004`).
"""

from __future__ import annotations

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
    assert_error,
    assert_ok,
    auth_headers,
)

_NON_CANONICAL_ENCODED_QUERY_VALUES = (
    "1_0",
    "%2010%20",
    "%0910%0a",
    "10%0a",
    "%2B10",
    "0010",
    "-0",
    "%D9%A1%D9%A0",  # "١٠"
    "%EF%BC%91%EF%BC%90",  # "１０"
)

_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
_FULLWIDTH_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")


def test_articles_get_rejects_non_canonical_int_query_params() -> None:
    """Ленты статей отвергают неканонические `int` query и принимают валидные."""
    for field_name in (
        "limit",
        "lower_date",
        "upper_date",
        "lower_rating",
        "upper_rating",
    ):
        for encoded_value in _NON_CANONICAL_ENCODED_QUERY_VALUES:
            answer = requests.get(
                f"{LOCALHOST}/articles/new?{field_name}={encoded_value}",
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": f"/{field_name}", "detail": "must be int"}
            ]

    ok_answer = requests.get(
        f"{LOCALHOST}/articles/new?limit=10&lower_rating=-5&upper_rating=0&lower_date=-1&upper_date=0",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_answer, 200)
    assert isinstance(ok_answer.json()["articles"], list)


def test_int_path_routes_reject_non_ascii_and_leading_zeros(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    """`<int:*>` маршруты дают 404 Problem Details на не-ASCII цифры и ведущие нули."""
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)

    article_arabic = str(article_id).translate(_ARABIC_DIGITS)
    article_fullwidth = str(article_id).translate(_FULLWIDTH_DIGITS)
    comment_arabic = str(comment_id).translate(_ARABIC_DIGITS)

    rejected_cases = (
        ("GET", f"/articles/{article_arabic}", None, None),
        ("GET", f"/articles/{article_fullwidth}", None, None),
        ("GET", f"/articles/00{article_id}", None, None),
        ("GET", f"/articles/0{article_id}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/articles/0{article_id}/like", None, None),
        ("DELETE", f"/articles/{article_arabic}/dislike", None, None),
        (
            "POST",
            f"/articles/0{article_id}/comments",
            None,
            {"text": "hi", "parent": -1},
        ),
        ("GET", f"/comments/{comment_arabic}", None, None),
        ("GET", f"/comments/00{comment_id}", None, None),
        ("GET", f"/comments/0{comment_id}/data", {"requested_data": ["likes"]}, None),
        ("PUT", f"/comments/0{comment_id}/like", None, None),
        ("DELETE", f"/comments/0{comment_id}/like", None, None),
        ("PUT", f"/comments/{comment_arabic}/dislike", None, None),
    )

    for method, path, params, body in rejected_cases:
        answer = requests.request(
            method,
            LOCALHOST + path,
            params=params,
            json=body,
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert answer.status_code == 404, (method, path, answer.text)
        assert answer.headers["Content-Type"] == "application/problem+json"
        assert answer.json()["type"] == "about:blank"

    # Валидные канонические ID маршрутизируются штатно.
    ok_article = requests.get(
        f"{LOCALHOST}/articles/{article_id}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_article, 200)
    assert ok_article.json()["article"]["comments"][0]["id"] == comment_id

    ok_comment = requests.get(
        f"{LOCALHOST}/comments/{comment_id}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_comment, 200)
    assert ok_comment.json()["id"] == comment_id

    # `/articles/0` матчится конвертером и доходит до хендлера (доменный 404 not-found).
    zero_article = requests.get(
        f"{LOCALHOST}/articles/0",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(zero_article, "not-found", "Cannot find article with id: 0")
