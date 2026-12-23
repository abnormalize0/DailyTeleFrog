"""
End-to-end тесты для контракта фильтрации, доступа гостя к `include_nonsub=false`
и keyset/cursor-пагинации `GET /articles` (см. decisions/0028).
"""

from collections.abc import Mapping, Sequence

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    AddArticleFixture,
    AddUserFixture,
    LikeArticleFixture,
)

ENDPOINT = "/articles"


def _get_feed(
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Выполняет GET /articles с указанными параметрами и заголовками."""
    return requests.get(
        LOCALHOST + ENDPOINT,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def test_articles_get_guest_include_nonsub_false_returns_401(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
) -> None:
    """Гость с include_nonsub=false получает 401 /errors/invalid-token."""
    _, _, _, _, token, _ = add_user()
    add_article(token, tags=["guest_feed_tag"])

    answer = _get_feed({"include_nonsub": "false"})
    assert_error(answer, "invalid-token", "Missing or invalid token")


def test_articles_get_filters_decoupled_and_inclusive_bounds(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """Фильтры дат и рейтинга независимы от sort_column и используют >= / <=."""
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

    # Узнаём точные creation_date всех трёх статей.
    all_resp = _get_feed(
        {
            "include_tags": tag,
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        }
    )
    assert_ok(all_resp)
    articles = all_resp.json()["articles"]
    dates_by_id = {item["id"]: item["creation_date"] for item in articles}
    assert set(dates_by_id.keys()) == {a1, a2, a3}

    # 1. sort_column="rating" + lower_date/upper_date (включительные границы):
    # отсекаем a1 и a3, оставляем только [a2] или окно [a1..a2].
    resp = _get_feed(
        {
            "include_tags": tag,
            "sort_column": "rating",
            "sort_direction": "descending",
            "lower_date": dates_by_id[a1],
            "upper_date": dates_by_id[a2],
        }
    )
    assert_ok(resp)
    ids = [item["id"] for item in resp.json()["articles"]]
    assert ids == [a2, a1]

    # 2. sort_column="creation_date" + lower_rating/upper_rating (>= / <=):
    # рейтинг в [0, 1] -> [a2, a1] по убыванию creation_date.
    resp = _get_feed(
        {
            "include_tags": tag,
            "sort_column": "creation_date",
            "sort_direction": "descending",
            "lower_rating": 0,
            "upper_rating": 1,
        }
    )
    assert_ok(resp)
    ids = [item["id"] for item in resp.json()["articles"]]
    assert ids == [a2, a1]

    # 3. Негативный: lower_date > upper_date и lower_rating > upper_rating -> 422.
    bad_date = _get_feed({"lower_date": 2000, "upper_date": 1000})
    assert_error(
        bad_date,
        "validation",
        "Wrong request parameters structure",
        errors=[
            {
                "pointer": "/lower_date",
                "detail": "must be less than or equal to upper_date",
            }
        ],
    )

    bad_rating = _get_feed({"lower_rating": 5, "upper_rating": 2})
    assert_error(
        bad_rating,
        "validation",
        "Wrong request parameters structure",
        errors=[
            {
                "pointer": "/lower_rating",
                "detail": "must be less than or equal to upper_rating",
            }
        ],
    )


def test_articles_get_cursor_pagination_and_validation(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """Cursor-пагинация проходит ленту без дублей/пропусков и валидирует параметры."""
    _, _, _, _, token1, _ = add_user()
    _, _, _, _, token2, _ = add_user()
    _, _, _, _, token3, _ = add_user()

    tag = "cursor_pag_tag"
    created = [add_article(token1, tags=[tag]) for _ in range(5)]
    # Зададим разные рейтинги: created[4] -> 2, created[2] -> 1, остальные -> 0.
    like_article(created[4], token2)
    like_article(created[4], token3)
    like_article(created[2], token2)

    # Проходим всю ленту по creation_date descending с limit=2.
    collected: list[int] = []
    cursor: str | None = None
    first_cursor: str | None = None
    pages_seen = 0
    while True:
        params: dict[str, str | int] = {
            "include_tags": tag,
            "sort_column": "creation_date",
            "sort_direction": "descending",
            "limit": 2,
        }
        if cursor is not None:
            params["cursor"] = cursor
        resp = _get_feed(params, auth_headers(token1))
        assert_ok(resp)
        body = resp.json()
        assert set(body) == {"articles", "next_cursor", "has_more"}
        collected.extend(item["id"] for item in body["articles"])
        pages_seen += 1
        if first_cursor is None:
            first_cursor = body["next_cursor"]
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        assert isinstance(body["next_cursor"], str)
        cursor = body["next_cursor"]

    assert pages_seen == 3
    assert collected == list(reversed(created))
    assert first_cursor is not None

    # Проходим всю ленту по rating descending с limit=2.
    rated_collected: list[int] = []
    cursor = None
    while True:
        params = {
            "include_tags": tag,
            "sort_column": "rating",
            "sort_direction": "descending",
            "limit": 2,
        }
        if cursor is not None:
            params["cursor"] = cursor
        resp = _get_feed(params)
        assert_ok(resp)
        body = resp.json()
        rated_collected.extend(item["id"] for item in body["articles"])
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]

    assert rated_collected == [
        created[4],
        created[2],
        created[3],
        created[1],
        created[0],
    ]

    # Негативные: невалидный cursor, cursor от другой сортировки, limit вне [1, 50].
    for bad_cursor in ("not-base64!!!", "e30=", ""):
        resp = _get_feed({"cursor": bad_cursor})
        assert_error(
            resp,
            "validation",
            "Wrong request parameters structure",
            errors=[{"pointer": "/cursor", "detail": "invalid cursor"}],
        )

    wrong_sort_resp = _get_feed({"sort_column": "rating", "cursor": first_cursor})
    assert_error(
        wrong_sort_resp,
        "validation",
        "Wrong request parameters structure",
        errors=[
            {
                "pointer": "/cursor",
                "detail": "cursor does not match current sort parameters",
            }
        ],
    )

    wrong_dir_resp = _get_feed(
        {
            "sort_column": "creation_date",
            "sort_direction": "ascending",
            "cursor": first_cursor,
        }
    )
    assert_error(
        wrong_dir_resp,
        "validation",
        "Wrong request parameters structure",
        errors=[
            {
                "pointer": "/cursor",
                "detail": "cursor does not match current sort parameters",
            }
        ],
    )

    for bad_limit, expected_detail in (
        (0, "must be at least 1"),
        (-1, "must be at least 1"),
        (51, "must be at most 50"),
    ):
        resp = _get_feed({"limit": bad_limit})
        assert_error(
            resp,
            "validation",
            "Wrong request parameters structure",
            errors=[{"pointer": "/limit", "detail": expected_detail}],
        )
