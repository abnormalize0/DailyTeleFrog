"""
End-to-end тесты для кросс-ленточной и кросс-периодной защиты `cursor`,
удалённого `GET /articles` (`405 Method Not Allowed`), пагинации и границ
рейтинга/дат в трёх лентах (`GET /articles/popular`, `GET /articles/new`,
`GET /articles/personal`, см. decisions/0035-split-article-feeds.md).
"""

from collections.abc import Mapping, Sequence

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddArticleFixture,
    AddUserFixture,
    LikeArticleFixture,
    assert_error,
    assert_ok,
    auth_headers,
)


def _get_feed(
    endpoint: str,
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Выполняет GET-запрос к указанному эндпоинту ленты."""
    return requests.get(
        LOCALHOST + endpoint,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def test_removed_get_articles_returns_405_and_allow_without_get() -> None:
    """AC-01 / REMOVED: GET /articles удалён и возвращает 405 Method Not Allowed."""
    answer = _get_feed("/articles")
    assert answer.status_code == 405, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == "about:blank"
    assert problem["status"] == 405
    assert "POST" in answer.headers["Allow"]
    assert "GET" not in answer.headers["Allow"]


def test_articles_personal_guest_returns_401(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
) -> None:
    """REQ-ART-013: гость на /articles/personal получает 401 /errors/invalid-token."""
    _, _, _, _, token, _ = add_user()
    add_article(token, tags=["guest_feed_tag"])

    answer = _get_feed("/articles/personal")
    assert_error(answer, "invalid-token", "Missing or invalid token")


def test_articles_feeds_inclusive_bounds_and_invalid_ranges(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-005: фильтры дат и рейтинга используют включительные >= / <=."""
    _, _, _, _, token1, _ = add_user()
    _, _, _, _, token2, _ = add_user()
    _, _, _, _, token3, _ = add_user()

    tag = "decoupled_bounds_tag"
    a1 = add_article(token1, tags=[tag])  # rating = 0, earliest
    a2 = add_article(token1, tags=[tag])  # rating = 1, middle
    a3 = add_article(token1, tags=[tag])  # rating = 2, latest

    like_article(a2, token2)
    like_article(a3, token2)
    like_article(a3, token3)

    all_resp = _get_feed("/articles/new", {"include_tags": tag})
    assert_ok(all_resp)
    articles = all_resp.json()["articles"]
    dates_by_id = {item["id"]: item["creation_date"] for item in articles}
    assert set(dates_by_id.keys()) == {a1, a2, a3}

    # Включительные границы дат и рейтинга на /articles/new.
    resp_dates = _get_feed(
        "/articles/new",
        {
            "include_tags": tag,
            "lower_date": dates_by_id[a1],
            "upper_date": dates_by_id[a2],
        },
    )
    assert_ok(resp_dates)
    assert [item["id"] for item in resp_dates.json()["articles"]] == [a2, a1]

    resp_rating = _get_feed(
        "/articles/new",
        {"include_tags": tag, "lower_rating": 0, "upper_rating": 1},
    )
    assert_ok(resp_rating)
    assert [item["id"] for item in resp_rating.json()["articles"]] == [a2, a1]

    # Включительные границы рейтинга на /articles/popular.
    resp_pop = _get_feed(
        "/articles/popular",
        {"include_tags": tag, "lower_rating": 0, "upper_rating": 1},
    )
    assert_ok(resp_pop)
    assert [item["id"] for item in resp_pop.json()["articles"]] == [a2, a1]


def test_cross_feed_and_cross_period_cursor_rejection(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-007: курсор другой ленты или периода отклоняется с 422."""
    author, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    reader_headers = auth_headers(reader_token)

    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{author}/subscription",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    tag = "cross_cursor_tag"
    created = [add_article(author_token, tags=[tag]) for _ in range(4)]
    like_article(created[3], reader_token)

    new_cursor = _get_feed(
        "/articles/new", {"include_tags": tag, "limit": 2}, reader_headers
    ).json()["next_cursor"]
    personal_cursor = _get_feed(
        "/articles/personal", {"include_tags": tag, "limit": 2}, reader_headers
    ).json()["next_cursor"]
    pop_day_cursor = _get_feed(
        "/articles/popular",
        {"include_tags": tag, "period": "day", "limit": 2},
        reader_headers,
    ).json()["next_cursor"]
    pop_all_cursor = _get_feed(
        "/articles/popular",
        {"include_tags": tag, "period": "all", "limit": 2},
        reader_headers,
    ).json()["next_cursor"]

    assert all(
        isinstance(c, str)
        for c in (new_cursor, personal_cursor, pop_day_cursor, pop_all_cursor)
    )

    # Все кросс-ленточные и кросс-периодные комбинации из Scenario Outline REQ-ART-007.
    mismatch_cases: tuple[tuple[str, dict[str, str]], ...] = (
        ("/articles/personal", {"cursor": new_cursor}),
        ("/articles/popular", {"cursor": new_cursor}),
        ("/articles/new", {"cursor": personal_cursor}),
        ("/articles/popular", {"cursor": personal_cursor}),
        ("/articles/new", {"cursor": pop_day_cursor}),
        ("/articles/personal", {"cursor": pop_day_cursor}),
        ("/articles/popular", {"period": "week", "cursor": pop_day_cursor}),
        ("/articles/popular", {"period": "all", "cursor": pop_day_cursor}),
        ("/articles/popular", {"period": "day", "cursor": pop_all_cursor}),
    )
    for target_endpoint, params in mismatch_cases:
        resp = _get_feed(target_endpoint, params, reader_headers)
        assert_error(
            resp,
            "validation",
            "Wrong request parameters structure",
            errors=[
                {
                    "pointer": "/cursor",
                    "detail": "cursor does not match current feed parameters",
                }
            ],
        )

    # Битый cursor и невалидный limit отклоняются на всех трёх лентах.
    for endpoint in ("/articles/popular", "/articles/new", "/articles/personal"):
        for bad_cursor in ("not-base64!!!", "e30=", ""):
            resp = _get_feed(endpoint, {"cursor": bad_cursor}, reader_headers)
            assert_error(
                resp,
                "validation",
                "Wrong request parameters structure",
                errors=[{"pointer": "/cursor", "detail": "invalid cursor"}],
            )
        for bad_limit, expected_detail in (
            (0, "must be at least 1"),
            (-1, "must be at least 1"),
            (51, "must be at most 50"),
        ):
            resp = _get_feed(endpoint, {"limit": bad_limit}, reader_headers)
            assert_error(
                resp,
                "validation",
                "Wrong request parameters structure",
                errors=[{"pointer": "/limit", "detail": expected_detail}],
            )
