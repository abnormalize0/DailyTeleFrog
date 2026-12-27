"""
Этот файл служит для хранения e2e-тестов API-метода «Своей ленты»
(`GET /articles/personal`, `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`,
`REQ-ART-010`, `REQ-ART-013`).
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
    check_endpoint_structure,
)

ENDPOINT = "/articles/personal"


def _get_personal(
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Выполняет GET /articles/personal с заданными параметрами и заголовками."""
    return requests.get(
        LOCALHOST + ENDPOINT,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def _feed_ids(answer: requests.Response) -> list[int]:
    """Достаёт id статей из успешного ответа ленты."""
    assert_ok(answer)
    return [article["id"] for article in answer.json()["articles"]]


def test_articles_personal_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-013 / REQ-ART-005..007 / REQ-ART-010: «Своя лента» — 401 гостю,
    пустая страница без подписок, OR подписок, приоритет ЧС, фильтры и пагинация.
    """
    check_endpoint_structure(ENDPOINT, "get")

    _, _, _, _, reader_token, _ = add_user()
    sub_author, _, _, _, sub_author_token, _ = add_user()
    other_author, _, _, _, other_token, _ = add_user()
    blocked_author, _, _, _, blocked_token, _ = add_user()
    reader_headers = auth_headers(reader_token)

    # Проверка, что гость и запрос с битым токеном получают 401 /errors/invalid-token.
    assert_error(_get_personal(), "invalid-token", "Missing or invalid token")
    assert_error(
        _get_personal(headers=auth_headers("bogus_token")),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что невалидные параметры отклоняются с 422 до проверки токена.
    for bad_params, pointer, detail in (
        ({"period": "week"}, "/period", "unknown field"),
        ({"sort_column": "creation_date"}, "/sort_column", "unknown field"),
        ({"sort_direction": "ascending"}, "/sort_direction", "unknown field"),
        ({"include_nonsub": "true"}, "/include_nonsub", "unknown field"),
        (
            {"lower_date": 2000, "upper_date": 1000},
            "/lower_date",
            "must be less than or equal to upper_date",
        ),
        (
            {"lower_rating": 5, "upper_rating": 1},
            "/lower_rating",
            "must be less than or equal to upper_rating",
        ),
    ):
        resp = _get_personal(bad_params)
        assert_error(resp, "validation", "Wrong request parameters structure")
        assert resp.json()["errors"] == [{"pointer": pointer, "detail": detail}]

    # Создаём статьи разных авторов и тегов.
    a_sub_author = add_article(sub_author_token, tags=["general"], preview_text="sa")
    a_both = add_article(sub_author_token, tags=["fav_tag"], preview_text="both")
    a_sub_tag = add_article(other_token, tags=["fav_tag"], preview_text="st")
    _a_unrelated = add_article(other_token, tags=["other_tag"], preview_text="other")
    a_blocked_author_with_fav_tag = add_article(
        blocked_token, tags=["fav_tag"], preview_text="ba"
    )
    a_sub_author_with_blocked_tag = add_article(
        sub_author_token, tags=["blocked_tag"], preview_text="bt"
    )
    like_article(a_both, reader_token)

    # Проверка, что без подписок «Своя лента» возвращает пустую страницу.
    empty_resp = _get_personal(headers=reader_headers)
    assert_ok(empty_resp)
    assert empty_resp.json() == {
        "articles": [],
        "next_cursor": None,
        "has_more": False,
    }

    # Оформляем подписки на автора и тег, а также ЧС на автора и тег.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{sub_author}/subscription",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/tags/subscription",
            params={"tag": "fav_tag"},
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{blocked_author}/blacklist",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/tags/blacklist",
            params={"tag": "blocked_tag"},
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка объединения OR без дубликатов, порядка creation_date DESC, id DESC
    # и строгого приоритета ЧС над подписками.
    feed_resp = _get_personal(headers=reader_headers)
    assert _feed_ids(feed_resp) == [a_sub_tag, a_both, a_sub_author]
    articles = feed_resp.json()["articles"]
    assert all("body" not in item for item in articles)
    assert a_blocked_author_with_fav_tag not in _feed_ids(feed_resp)
    assert a_sub_author_with_blocked_tag not in _feed_ids(feed_resp)

    # Проверка, что ЧС имеет приоритет даже при явных include_authors / include_tags.
    assert (
        _feed_ids(_get_personal({"include_authors": blocked_author}, reader_headers))
        == []
    )
    assert (
        _feed_ids(_get_personal({"include_tags": "blocked_tag"}, reader_headers)) == []
    )

    # Проверка фильтров рейтинга, дат, тегов и авторов поверх подписок.
    assert _feed_ids(_get_personal({"lower_rating": 1}, reader_headers)) == [a_both]
    assert _feed_ids(
        _get_personal({"include_authors": other_author}, reader_headers)
    ) == [a_sub_tag]
    assert _feed_ids(_get_personal({"exclude_tags": "fav_tag"}, reader_headers)) == [
        a_sub_author
    ]

    # Проверка пагинации через cursor (limit=2 -> 2 страницы без дублей).
    p1 = _get_personal({"limit": 2}, reader_headers)
    assert _feed_ids(p1) == [a_sub_tag, a_both]
    assert p1.json()["has_more"] is True
    c1 = p1.json()["next_cursor"]
    assert isinstance(c1, str)

    p2 = _get_personal({"limit": 2, "cursor": c1}, reader_headers)
    assert _feed_ids(p2) == [a_sub_author]
    assert p2.json()["has_more"] is False
    assert p2.json()["next_cursor"] is None

    # Проверка наихудшего по числу таблиц запроса: подписки + 30 уникальных
    # элементов во всех четырёх списочных фильтрах + границы рейтинга.
    max_tags = [f"pers_limit_tag_{i}" for i in range(30)]
    max_art = add_article(sub_author_token, tags=max_tags)
    max_resp = _get_personal(
        {
            "upper_rating": 10,
            "lower_rating": -10,
            "include_tags": max_tags,
            "exclude_tags": [f"ex_tag_{i}" for i in range(30)],
            "include_authors": [
                sub_author,
                *[f"in_author_{i}" for i in range(29)],
            ],
            "exclude_authors": [f"ex_author_{i}" for i in range(30)],
        },
        headers=reader_headers,
    )
    assert max_art in _feed_ids(max_resp)
