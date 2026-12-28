"""
Этот файл служит для хранения e2e-тестов API-метода ленты «Новая»
(`GET /articles/new`, `REQ-ART-005`, `REQ-ART-006`, `REQ-ART-007`,
`REQ-ART-010`, `REQ-ART-012`).
Решения: decisions/0014, decisions/0035.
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

ENDPOINT = "/articles/new"


def _get_new(
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Выполняет GET /articles/new с заданными параметрами и заголовками."""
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


def test_articles_new_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-012 / REQ-ART-005..007 / REQ-ART-010: хронологическая лента «Новая»,
    фильтры дат/рейтинга/тегов/авторов, ЧС, гостевой и авторизованный доступ, пагинация.
    """
    check_endpoint_structure(ENDPOINT, "get")

    username, _, _, _, access_token, _ = add_user()
    username2, _, _, _, access_token2, _ = add_user()
    _, _, _, _, liker_token, _ = add_user()
    headers = auth_headers(access_token)

    article_1 = add_article(access_token, tags=["tag1", "tag2"], preview_text="text1")
    article_2 = add_article(access_token, tags=["tag2", "tag3"], preview_text="text2")
    like_article(article_2, access_token2)

    article_3 = add_article(access_token, tags=["tag1", "tag4"], preview_text="text3")
    like_article(article_3, access_token2)
    like_article(article_3, liker_token)

    # Проверка, что схема OpenAPI для /articles/new содержит limit/cursor/даты/рейтинг
    # и не содержит period, sort_column, sort_direction, include_nonsub.
    openapi_spec = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    ).json()
    get_params = {
        param["name"]: param["schema"]
        for param in openapi_spec["paths"][ENDPOINT]["get"]["parameters"]
        if param["in"] == "query"
    }
    assert get_params["limit"]["minimum"] == 1
    assert get_params["limit"]["maximum"] == 50
    assert get_params["limit"]["default"] == 20
    assert "lower_date" in get_params
    assert "upper_date" in get_params
    for forbidden in ("period", "sort_column", "sort_direction", "include_nonsub"):
        assert forbidden not in get_params

    # Проверка, что невалидный limit, удалённые параметры и дубликаты отклоняются с 422
    # до обращения к БД (даже при невалидном токене возвращается 422, а не 401).
    for bad_params, pointer, expected_detail in (
        ({"limit": 0}, "/limit", "must be at least 1"),
        ({"limit": -2}, "/limit", "must be at least 1"),
        ({"limit": 51}, "/limit", "must be at most 50"),
        ({"period": "day"}, "/period", "unknown field"),
        ({"sort_column": "creation_date"}, "/sort_column", "unknown field"),
        ({"sort_direction": "ascending"}, "/sort_direction", "unknown field"),
        ({"include_nonsub": "false"}, "/include_nonsub", "unknown field"),
        ({"upper_date": ["100", "bogus"]}, "/upper_date", "must not be repeated"),
        (
            {"lower_date": 2000, "upper_date": 1000},
            "/lower_date",
            "must be less than or equal to upper_date",
        ),
        (
            {"lower_rating": 5, "upper_rating": 2},
            "/lower_rating",
            "must be less than or equal to upper_rating",
        ),
    ):
        answer = _get_new(bad_params, auth_headers("bogus_token"))
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": pointer, "detail": expected_detail}
        ]

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = _get_new(headers=auth_headers("bogus_token"))
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что «Новая» сортирует по creation_date DESC, id DESC без body.
    answer = _get_new(headers=headers)
    assert _feed_ids(answer) == [article_3, article_2, article_1]
    page = answer.json()["articles"]
    for item in page:
        assert "body" not in item
        assert set(item["article_preview"].keys()) == {"text", "image"}
        assert "tags" in item
        assert "creation_date" in item
        assert "author_preview" in item
        assert "likes" in item
        assert "dislikes" in item
        assert "rating" in item
        assert "comments_count" in item
        assert "is_liked" in item
        assert "is_disliked" in item
    assert [item["article_preview"] for item in page] == [
        {"text": "text3", "image": ""},
        {"text": "text2", "image": ""},
        {"text": "text1", "image": ""},
    ]
    assert page[0]["author_preview"]["username"] == username

    # Проверка включительных границ дат и рейтинга.
    dates_by_id = {item["id"]: item["creation_date"] for item in page}
    assert _feed_ids(
        _get_new(
            {
                "lower_date": dates_by_id[article_1],
                "upper_date": dates_by_id[article_2],
            }
        )
    ) == [article_2, article_1]
    assert _feed_ids(_get_new({"lower_rating": 1, "upper_rating": 2})) == [
        article_3,
        article_2,
    ]

    # Проверка include_tags / exclude_tags (включая дубликаты по регистру/диакритике).
    assert _feed_ids(_get_new({"include_tags": ["tag1", "tag4"]}, headers)) == [
        article_3
    ]
    assert _feed_ids(_get_new({"include_tags": ["Tag1", "tag1"]}, headers)) == [
        article_3,
        article_1,
    ]
    assert _feed_ids(_get_new({"exclude_tags": "tag4"}, headers)) == [
        article_2,
        article_1,
    ]

    yo_article = add_article(access_token, tags=["ёж"], preview_text="yo")
    assert _feed_ids(_get_new({"include_tags": ["ёж", "еж"]}, headers)) == [yo_article]

    # Проверка include_authors / exclude_authors и глобального чёрного списка.
    assert _feed_ids(_get_new({"include_authors": username2}, headers)) == []
    assert _feed_ids(_get_new({"exclude_authors": username}, headers)) == []

    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{username2}/blacklist",
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    article_4 = add_article(access_token2, tags=["tag5"], preview_text="text4")
    assert article_4 not in _feed_ids(_get_new(headers=headers))
    assert article_4 not in _feed_ids(
        _get_new({"include_authors": username2}, headers=headers)
    )

    # Проверка, что гость видит общую ленту с is_liked/is_disliked == false.
    guest_resp = _get_new({"include_authors": username2})
    assert _feed_ids(guest_resp) == [article_4]
    assert guest_resp.json()["articles"][0]["is_liked"] is False
    assert guest_resp.json()["articles"][0]["is_disliked"] is False

    # Проверка пагинации через cursor без дубликатов и пропусков.
    _, _, _, _, access_token3, _ = add_user()
    paginated_ids = [
        add_article(
            access_token3,
            tags=["pagination_tag"],
            preview_text=f"page_text_{i}",
        )
        for i in range(7)
    ]
    first_page = _get_new({"limit": 5, "include_tags": "pagination_tag"})
    assert _feed_ids(first_page) == list(reversed(paginated_ids))[:5]
    assert first_page.json()["has_more"] is True
    next_cursor = first_page.json()["next_cursor"]
    assert isinstance(next_cursor, str)

    second_page = _get_new(
        {"limit": 5, "cursor": next_cursor, "include_tags": "pagination_tag"}
    )
    assert _feed_ids(second_page) == list(reversed(paginated_ids))[5:]
    assert second_page.json()["has_more"] is False
    assert second_page.json()["next_cursor"] is None


def test_articles_new_deleted_author_filters(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    """REQ-ART-005 / REQ-USR-010: удалённые авторы обезличены и скрыты в фильтрах."""
    deleted_username, deleted_password, _, _, deleted_token, _ = add_user()
    active_username, _, _, _, active_token, _ = add_user()

    deleted_article = add_article(deleted_token)
    active_article = add_article(active_token)

    answer = requests.delete(
        LOCALHOST + "/users/me",
        json={"password": deleted_password},
        headers=auth_headers(deleted_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    answer = _get_new()
    assert_ok(answer)
    articles_by_id = {item["id"]: item for item in answer.json()["articles"]}
    assert deleted_article in articles_by_id
    assert active_article in articles_by_id
    assert articles_by_id[deleted_article]["author_preview"] == {"is_deleted": True}

    assert _feed_ids(_get_new({"include_authors": deleted_username})) == []
    assert _feed_ids(_get_new({"include_authors": deleted_username.upper()})) == []
    assert _feed_ids(
        _get_new({"include_authors": [deleted_username, active_username]})
    ) == [active_article]

    for excluded in (deleted_username, deleted_username.upper()):
        ids = _feed_ids(_get_new({"exclude_authors": excluded}))
        assert deleted_article in ids
        assert active_article in ids

    ids = _feed_ids(_get_new({"exclude_authors": [deleted_username, active_username]}))
    assert deleted_article in ids
    assert active_article not in ids


def test_articles_new_filter_lists_max_items(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    """REQ-ART-005: списочные фильтры ограничены 30 элементами без 500 в MySQL."""
    filter_fields = (
        "include_tags",
        "exclude_tags",
        "include_authors",
        "exclude_authors",
    )

    openapi_spec = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    ).json()
    for path in ("/articles/popular", "/articles/new", "/articles/personal"):
        get_params = {
            param["name"]: param["schema"]
            for param in openapi_spec["paths"][path]["get"]["parameters"]
            if param["in"] == "query"
        }
        for field in filter_fields:
            assert get_params[field]["maxItems"] == 30

    for field in filter_fields:
        for values in ([f"v{i}" for i in range(31)], ["dup"] * 31):
            answer = _get_new({field: values})
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": f"/{field}", "detail": "must contain at most 30 items"}
            ]

    _, _, _, _, author_token, _ = add_user()
    tags = [f"limit_tag_{i}" for i in range(30)]
    article_id = add_article(author_token, tags=tags)
    assert article_id in _feed_ids(_get_new({"include_tags": tags}))


def test_articles_feeds_bounds_and_cross_cursor_rejection(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    """REQ-ART-005, REQ-ART-007, decisions/0035: включительные границы дат/рейтинга
    и кросс-ленточная/кросс-периодная защита cursor на всех трёх лентах.
    """
    author, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    _, _, _, _, voter_token, _ = add_user()
    reader_headers = auth_headers(reader_token)

    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{author}/subscription",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    tag = "cross_bounds_tag"
    a1 = add_article(author_token, tags=[tag])  # rating=0
    a2 = add_article(author_token, tags=[tag])  # rating=1
    a3 = add_article(author_token, tags=[tag])  # rating=2
    a4 = add_article(author_token, tags=[tag])  # rating=0
    like_article(a2, reader_token)
    like_article(a3, reader_token)
    like_article(a3, voter_token)

    # Включительные границы дат и рейтинга на /new и /popular.
    all_resp = _get_new({"include_tags": tag})
    assert_ok(all_resp)
    dates = {item["id"]: item["creation_date"] for item in all_resp.json()["articles"]}
    assert _feed_ids(
        _get_new(
            {"include_tags": tag, "lower_date": dates[a1], "upper_date": dates[a2]}
        )
    ) == [a2, a1]
    assert _feed_ids(
        _get_new({"include_tags": tag, "lower_rating": 1, "upper_rating": 2})
    ) == [a3, a2]
    assert _feed_ids(
        requests.get(
            LOCALHOST + "/articles/popular",
            params={"include_tags": tag, "lower_rating": "1", "upper_rating": "2"},
            timeout=REQUEST_TIMEOUT_S,
        )
    ) == [a3, a2]

    # Кросс-ленточные и кросс-периодные курсоры отклоняются с 422.
    def _feed(ep: str, params: Mapping[str, str | int]) -> requests.Response:
        return requests.get(
            LOCALHOST + ep,
            params=params,
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        )

    new_c = _feed("/articles/new", {"include_tags": tag, "limit": 2}).json()[
        "next_cursor"
    ]
    pers_c = _feed("/articles/personal", {"include_tags": tag, "limit": 2}).json()[
        "next_cursor"
    ]
    day_c = _feed(
        "/articles/popular", {"include_tags": tag, "period": "day", "limit": 2}
    ).json()["next_cursor"]
    all_c = _feed(
        "/articles/popular", {"include_tags": tag, "period": "all", "limit": 2}
    ).json()["next_cursor"]
    assert all(isinstance(c, str) for c in (new_c, pers_c, day_c, all_c))

    for target_ep, params in (
        ("/articles/personal", {"cursor": new_c}),
        ("/articles/popular", {"cursor": new_c}),
        ("/articles/new", {"cursor": pers_c}),
        ("/articles/popular", {"cursor": pers_c}),
        ("/articles/new", {"cursor": day_c}),
        ("/articles/personal", {"cursor": day_c}),
        ("/articles/popular", {"period": "week", "cursor": day_c}),
        ("/articles/popular", {"period": "all", "cursor": day_c}),
        ("/articles/popular", {"period": "day", "cursor": all_c}),
    ):
        assert_error(
            _feed(target_ep, params),
            "validation",
            "Wrong request parameters structure",
            errors=[
                {
                    "pointer": "/cursor",
                    "detail": "cursor does not match current feed parameters",
                }
            ],
        )

    for ep in ("/articles/popular", "/articles/new", "/articles/personal"):
        for bad_cursor in ("not-base64!!!", "e30=", ""):
            assert_error(
                _feed(ep, {"cursor": bad_cursor}),
                "validation",
                "Wrong request parameters structure",
                errors=[{"pointer": "/cursor", "detail": "invalid cursor"}],
            )
        for bad_limit, detail in (
            (0, "must be at least 1"),
            (-1, "must be at least 1"),
            (51, "must be at most 50"),
        ):
            assert_error(
                _feed(ep, {"limit": bad_limit}),
                "validation",
                "Wrong request parameters structure",
                errors=[{"pointer": "/limit", "detail": detail}],
            )
    assert a4 in dates
