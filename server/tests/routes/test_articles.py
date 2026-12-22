"""
Этот файл служит для хранения тестов на API-методы пути /articles: публикация
статьи (POST) и лента статей (GET).
"""

from collections.abc import Mapping, Sequence

import requests

from tests.helpers import (
    BAD_BODY_ERROR,
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    check_endpoint_structure,
    AddArticleFixture,
    AddUserFixture,
    LikeArticleFixture,
)

ENDPOINT = "/articles"


def _get_articles(
    params: Mapping[str, str | int | Sequence[str | int]] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    return requests.get(
        LOCALHOST + ENDPOINT,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def _feed_ids(answer: requests.Response) -> list[int]:
    """Достаёт id статей из успешного ответа ленты.

    Args:
        answer: ответ GET /articles.

    Returns:
        Список id статей в порядке выдачи.
    """
    assert_ok(answer)
    return [article["id"] for article in answer.json()["articles"]]


def test_articles_post(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    check_endpoint_structure(ENDPOINT, "post")

    _, _, _, _, access_token, _ = add_user()
    article = {
        "title": "test_name",
        "preview_text": "test preview",
        "preview_image": "https://cdn.example.com/ref.png",
        "tags": ["tag1", "tag2", "tag3"],
        "body": [
            {"type": "heading", "content": "Раздел 1"},
            {"type": "text", "content": "text"},
            {"type": "rating", "content": "9/10\nОтлично"},
            {"type": "video", "content": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
            {"type": "image", "content": "https://cdn.example.com/pic.png"},
        ],
    }

    # happy path
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json=article,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    article_id = answer.json()["article_id"]
    assert answer.headers["Location"] == f"/articles/{article_id}"

    # Проверка, что статья действительно доступна по адресу из Location
    # и содержит собранный сервером article_preview и структурированный body.
    created_resp = requests.get(
        LOCALHOST + answer.headers["Location"], timeout=REQUEST_TIMEOUT_S
    )
    assert_ok(created_resp)
    created_article = created_resp.json()["article"]
    assert created_article["body"] == article["body"]
    assert created_article["article_preview"] == {
        "text": "test preview",
        "image": "https://cdn.example.com/ref.png",
    }

    # Проверка, что значения предельной длины реально сохраняются: 64 блока по
    # 2048 четырёхбайтовых эмодзи/символов (~530 КБ в MEDIUMTEXT), title 256,
    # preview_text 2048, preview_image 2048, 30 тегов по 64 символа.
    url_prefix = "https://cdn.example.com/"
    max_url = url_prefix + ("a" * (2048 - len(url_prefix)))
    long_article = {
        "title": "t" * 256,
        "preview_text": "п" * 2048,
        "preview_image": max_url,
        "tags": [f"т{i:02d}" + ("т" * 61) for i in range(30)],
        "body": [{"type": "text", "content": "🐸" * 2048} for _ in range(64)],
    }
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json=long_article,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)

    # Проверка граничных нарушений (N + 1) и невалидных URL/превью с 422.
    over_limit_cases = [
        ({**article, "title": "t" * 257}, "/title"),
        ({**article, "body": [{"type": "text", "content": "ok"}] * 65}, "/body"),
        (
            {**article, "body": [{"type": "text", "content": "x" * 2049}]},
            "/body/0/content",
        ),
        (
            {**article, "body": [{"type": "image", "content": "javascript:alert(1)"}]},
            "/body/0/content",
        ),
        (
            {**article, "body": [{"type": "video", "content": "not-a-url"}]},
            "/body/0/content",
        ),
        ({**article, "preview_text": "п" * 2049}, "/preview_text"),
        ({**article, "preview_image": max_url + "a"}, "/preview_image"),
        ({**article, "preview_image": "not-a-url"}, "/preview_image"),
        (
            {
                "title": "Без превью",
                "body": [{"type": "image", "content": "https://cdn.example.com/m.png"}],
            },
            "/preview_text",
        ),
    ]
    for bad_payload, expected_pointer in over_limit_cases:
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            json=bad_payload,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert any(
            err["pointer"] == expected_pointer for err in answer.json()["errors"]
        ), (expected_pointer, answer.json())

    # Пост из одной картинки (только preview_image, без preview_text) допустим.
    image_only_answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={
            "title": "Мем",
            "body": [{"type": "image", "content": "https://cdn.example.com/meme.png"}],
            "preview_image": "https://cdn.example.com/meme-cover.png",
        },
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(image_only_answer, 201)
    image_only_id = image_only_answer.json()["article_id"]
    image_only_data = requests.get(
        f"{LOCALHOST}/articles/{image_only_id}", timeout=REQUEST_TIMEOUT_S
    ).json()["article"]
    assert image_only_data["article_preview"] == {
        "text": "",
        "image": "https://cdn.example.com/meme-cover.png",
    }

    # Проверка, что нельзя выставить статье одинаковые теги, в том числе отличающиеся
    # только регистром, и что статья при этом не создаётся.
    articles_before = len(
        requests.get(LOCALHOST + ENDPOINT, timeout=REQUEST_TIMEOUT_S).json()["articles"]
    )
    for tags in (["tag1", "tag1"], ["Tag1", "tag1"]):
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            json={**article, "tags": tags},
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Article tags must be unique")
        assert answer.json()["errors"] == [
            {"pointer": "/tags", "detail": "must not contain duplicates"}
        ]
    articles_after = len(
        requests.get(LOCALHOST + ENDPOINT, timeout=REQUEST_TIMEOUT_S).json()["articles"]
    )
    assert articles_after == articles_before

    # Проверка, что пустой тег отвергается, а статья при этом не создаётся.
    articles_before = len(
        requests.get(LOCALHOST + ENDPOINT, timeout=REQUEST_TIMEOUT_S).json()["articles"]
    )
    for tag in ("", " \t\n", "\u200b"):
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            json={**article, "tags": ["tag1", tag]},
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/tags/1", "detail": "items must not be blank"}
        ]
    articles_after = len(
        requests.get(LOCALHOST + ENDPOINT, timeout=REQUEST_TIMEOUT_S).json()["articles"]
    )
    assert articles_after == articles_before

    # Проверка, что тег обязан быть строкой.
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={**article, "tags": [1]},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")

    # Проверка, что статья с пустым списком тегов публикуется без тегов.
    article_id = add_article(access_token, tags=[])
    assert (
        requests.get(
            f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
        ).json()["article"]["tags"]
        == []
    )

    # Проверка, что без токена статью не опубликовать.
    assert_error(
        requests.post(LOCALHOST + ENDPOINT, json=article, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что тело не в формате JSON даёт 400 /errors/bad-request, а не 500.
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        data="{not json",
        headers={**auth_headers(access_token), "Content-Type": "application/json"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "bad-request", BAD_BODY_ERROR)

    # Проверка, что многострочный текст в body и preview_text с \n/\r/\t
    # принимается, а вложенный NUL-байт в body отклоняется с 422.
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={
            "title": "Многострочный контент",
            "preview_text": "строка 1\n\tстрока 2",
            "body": [{"type": "text", "content": "абзац 1\r\n\tабзац 2"}],
        },
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)

    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={
            **article,
            "body": [{"type": "text", "content": "bad\x00value"}],
        },
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/body", "detail": "must be valid Unicode text"}
    ]


def test_articles_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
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

    # Проверка, что допустимые значения sort_column и sort_direction отдаются в OpenAPI.
    openapi_spec = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    ).json()
    get_params = {
        param["name"]: param["schema"]
        for param in openapi_spec["paths"]["/articles"]["get"]["parameters"]
        if param["in"] == "query"
    }
    assert get_params["sort_column"]["enum"] == ["creation_date", "rating"]
    assert get_params["sort_direction"]["enum"] == ["descending", "ascending"]

    # Проверка, что ограничения limit и cursor отдаются в OpenAPI.
    assert get_params["limit"]["minimum"] == 1
    assert get_params["limit"]["maximum"] == 50
    assert get_params["limit"]["default"] == 20
    assert "indexes" not in get_params

    # Проверка, что невалидный limit отклоняется с 422 до обращения к БД
    # (даже с невалидным токеном возвращается 422, а не 401).
    for bad_limit, expected_detail in (
        (0, "must be at least 1"),
        (-2, "must be at least 1"),
        (51, "must be at most 50"),
    ):
        answer = requests.get(
            LOCALHOST + ENDPOINT,
            params={"limit": bad_limit},
            headers=auth_headers("bogus_token"),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/limit", "detail": expected_detail}
        ]

    # invalid sort_column / sort_direction values
    answer = _get_articles({"sort_column": "bogus_column"}, headers)
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {
            "pointer": "/sort_column",
            "detail": "must be one of ['creation_date', 'rating']",
        }
    ]

    answer = _get_articles({"sort_direction": "sideways"}, headers)
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {
            "pointer": "/sort_direction",
            "detail": "must be one of ['descending', 'ascending']",
        }
    ]

    # Проверка, что дублирующиеся скалярные query-параметры отклоняются с 422.
    for extra_params, pointer in (
        ({"sort_column": ["rating", "creation_date"]}, "/sort_column"),
        ({"sort_column": ["rating", "a\x00b"]}, "/sort_column"),
        ({"upper_date": ["100", "bogus"]}, "/upper_date"),
        ({"include_nonsub": ["true", "false"]}, "/include_nonsub"),
    ):
        answer = _get_articles(extra_params, headers)
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": pointer, "detail": "must not be repeated"}
        ]

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # happy path: sort by rating, descending
    answer = _get_articles(
        {
            "sort_column": "rating",
            "sort_direction": "descending",
        },
        headers,
    )
    assert _feed_ids(answer) == [article_3, article_2, article_1]
    page = answer.json()["articles"]
    for article in page:
        assert "article_preview" in article
        assert set(article["article_preview"].keys()) == {"text", "image"}
        assert "tags" in article
        assert "creation_date" in article
        assert "author_preview" in article
        assert "likes" in article
        assert "dislikes" in article
        assert "rating" in article
        assert "comments_count" in article
        assert "is_liked" in article
        assert "is_disliked" in article
    assert [item["article_preview"] for item in page] == [
        {"text": "text3", "image": ""},
        {"text": "text2", "image": ""},
        {"text": "text1", "image": ""},
    ]
    assert page[0]["author_preview"]["username"] == username

    # sort by rating, ascending
    answer = _get_articles(
        {
            "sort_column": "rating",
            "sort_direction": "ascending",
        },
        headers,
    )
    assert _feed_ids(answer) == [article_1, article_2, article_3]

    # sort by creation_date, descending (default)
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert _feed_ids(answer) == [article_3, article_2, article_1]

    # sort by creation_date, ascending
    answer = _get_articles(
        {
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        },
        headers,
    )
    assert _feed_ids(answer) == [article_1, article_2, article_3]

    # include_tags: only articles having ALL requested tags
    answer = _get_articles({"include_tags": ["tag1", "tag4"]}, headers)
    assert _feed_ids(answer) == [article_3]

    # include_tags: дубликаты по регистру и диакритике не ломают выборку.
    answer = _get_articles({"include_tags": ["Tag1", "tag1"]}, headers)
    assert _feed_ids(answer) == [article_3, article_1]

    # exclude_tags
    answer = _get_articles(
        {
            "sort_column": "creation_date",
            "sort_direction": "ascending",
            "exclude_tags": "tag4",
        },
        headers,
    )
    assert _feed_ids(answer) == [article_1, article_2]

    # include_authors / exclude_authors
    answer = _get_articles({"include_authors": username2}, headers)
    assert _feed_ids(answer) == []

    answer = _get_articles({"exclude_authors": username}, headers)
    assert _feed_ids(answer) == []

    # bounds on rating (inclusive: rating >= 1 -> [article_3, article_2])
    answer = _get_articles(
        {
            "sort_column": "rating",
            "sort_direction": "descending",
            "lower_rating": 1,
        },
        headers,
    )
    assert _feed_ids(answer) == [article_3, article_2]

    # blacklist: blocked authors are always excluded
    answer = requests.put(
        f"{LOCALHOST}/users/{username2}/blacklist",
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    article_4 = add_article(access_token2, tags=["tag5"], preview_text="text4")
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert article_4 not in _feed_ids(answer)

    # subscriptions: include_nonsub=false restricts to subscribed tags/authors
    answer = requests.put(
        LOCALHOST + "/tags/subscription",
        params={"tag": "tag4"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = _get_articles({"include_nonsub": "false"}, headers)
    assert _feed_ids(answer) == [article_3]

    # unlogged users can browse general feed (запрос без заголовка Authorization)
    answer = requests.get(LOCALHOST + ENDPOINT, timeout=REQUEST_TIMEOUT_S)
    assert article_4 in _feed_ids(answer)

    # pagination across cursors
    _, _, _, _, access_token3, _ = add_user()
    paginated_ids = []
    for i in range(7):
        paginated_ids.append(
            add_article(
                access_token3,
                tags=["pagination_tag"],
                preview_text=f"page_text_{i}",
            )
        )
    first_page = _get_articles(
        {
            "limit": 5,
            "include_tags": "pagination_tag",
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        }
    )
    assert _feed_ids(first_page) == paginated_ids[:5]
    assert first_page.json()["has_more"] is True
    next_cursor = first_page.json()["next_cursor"]
    assert isinstance(next_cursor, str)

    second_page = _get_articles(
        {
            "limit": 5,
            "cursor": next_cursor,
            "include_tags": "pagination_tag",
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        }
    )
    assert _feed_ids(second_page) == paginated_ids[5:]
    assert second_page.json()["has_more"] is False
    assert second_page.json()["next_cursor"] is None

    yo_article = add_article(access_token, tags=["ёж"], preview_text="yo")
    answer = _get_articles({"include_tags": ["ёж", "еж"]}, headers)
    assert _feed_ids(answer) == [yo_article]


def test_articles_get_deleted_author_filters(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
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

    # В обычной ленте без фильтров статья удалённого автора остаётся видимой
    # с обезличенным author_preview.
    answer = _get_articles()
    assert_ok(answer)
    page = answer.json()["articles"]
    articles_by_id = {item["id"]: item for item in page}
    assert deleted_article in articles_by_id
    assert active_article in articles_by_id
    assert articles_by_id[deleted_article]["author_preview"] == {"is_deleted": True}

    assert _feed_ids(_get_articles({"include_authors": deleted_username})) == []
    assert _feed_ids(_get_articles({"include_authors": deleted_username.upper()})) == []
    assert _feed_ids(
        _get_articles({"include_authors": [deleted_username, active_username]})
    ) == [active_article]

    for excluded in (deleted_username, deleted_username.upper()):
        ids = _feed_ids(_get_articles({"exclude_authors": excluded}))
        assert deleted_article in ids
        assert active_article in ids

    ids = _feed_ids(
        _get_articles({"exclude_authors": [deleted_username, active_username]})
    )
    assert deleted_article in ids
    assert active_article not in ids


def test_articles_get_filter_lists_max_items(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    filter_fields = (
        "include_tags",
        "exclude_tags",
        "include_authors",
        "exclude_authors",
    )

    # Проверка, что ограничение maxItems для фильтров отдаётся в OpenAPI.
    openapi_spec = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    ).json()
    get_params = {
        param["name"]: param["schema"]
        for param in openapi_spec["paths"]["/articles"]["get"]["parameters"]
        if param["in"] == "query"
    }
    for field in filter_fields:
        assert get_params[field]["maxItems"] == 30

    # Проверка, что более 30 элементов (уникальных или с повторами) отклоняются с 422.
    for field in filter_fields:
        for values in ([f"v{i}" for i in range(31)], ["dup"] * 31):
            answer = _get_articles({field: values})
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": f"/{field}", "detail": "must contain at most 30 items"}
            ]

    # Проверка, что ровно 30 уникальных тегов в include_tags находят статью в MySQL
    # и не приводят к 500 (лимит таблиц MySQL в join-блоке).
    author_username, _, _, _, author_token, _ = add_user()
    _, _, _, _, reader_token, _ = add_user()
    tags = [f"limit_tag_{i}" for i in range(30)]
    article_id = add_article(author_token, tags=tags)

    answer = _get_articles({"include_tags": tags})
    assert article_id in _feed_ids(answer)

    # Проверка наихудшего по числу таблиц запроса: авторизованный пользователь с
    # реальными подписками (чтобы MySQL не отсёк ветку как Impossible WHERE),
    # сортировкой и границами по рейтингу, include_nonsub=false и 30 уникальными
    # элементами в каждом из четырёх списочных фильтров.
    sub_tag_answer = requests.put(
        LOCALHOST + "/tags/subscription",
        params={"tag": tags[0]},
        headers=auth_headers(reader_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(sub_tag_answer, 204)
    sub_user_answer = requests.put(
        f"{LOCALHOST}/users/{author_username}/subscription",
        headers=auth_headers(reader_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(sub_user_answer, 204)

    answer = _get_articles(
        {
            "sort_column": "rating",
            "upper_rating": 10,
            "lower_rating": -10,
            "include_nonsub": "false",
            "include_tags": tags,
            "exclude_tags": [f"ex_tag_{i}" for i in range(30)],
            "include_authors": [
                author_username,
                *[f"in_author_{i}" for i in range(29)],
            ],
            "exclude_authors": [f"ex_author_{i}" for i in range(30)],
        },
        headers=auth_headers(reader_token),
    )
    assert article_id in _feed_ids(answer)


def test_articles_post_rejects_deeply_nested_json(add_user: AddUserFixture) -> None:
    """Глубоко вложенный JSON в body должен возвращать 422, а не 500 RecursionError."""
    _, _, _, _, access_token, _ = add_user()
    headers = {**auth_headers(access_token), "Content-Type": "application/json"}

    for depth in (100, 500, 1500):
        nested = '{"a":' * depth + "1" + "}" * depth
        payload = '{"title":"nested","body":[' + nested + '],"preview_text":"ok"}'
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            data=payload.encode("utf-8"),
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")


def test_articles_post_rejects_non_finite_floats(add_user: AddUserFixture) -> None:
    """NaN/Infinity/-Infinity в body должны отклоняться с 422."""
    _, _, _, _, access_token, _ = add_user()
    headers = {**auth_headers(access_token), "Content-Type": "application/json"}

    articles_before = len(_feed_ids(_get_articles()))

    for token in ("NaN", "Infinity", "-Infinity"):
        payload = (
            f'{{"title": "nan_test", '
            f'"body": [{{"type": "text", "content": {token}}}], '
            f'"preview_text": "ok"}}'
        )
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            data=payload.encode("utf-8"),
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/body", "detail": "must not contain NaN or Infinity"}
        ]

    articles_after = len(_feed_ids(_get_articles()))
    assert articles_after == articles_before


def test_articles_get_stable_pagination_with_equal_ratings(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    """Лента при равных рейтингах стабильно пагинируется по Article.id."""
    _, _, _, _, author_token, _ = add_user()
    # Все 7 статей имеют одинаковый рейтинг 0; размер порции = 5.
    created_ids = [add_article(author_token) for _ in range(7)]

    # Сортировка по рейтингу (descending): вторичный ключ id DESC.
    page0 = _get_articles(
        {"limit": 5, "sort_column": "rating", "sort_direction": "descending"}
    )
    assert _feed_ids(page0) == list(reversed(created_ids))[:5]
    assert page0.json()["has_more"] is True
    page1 = _get_articles(
        {
            "limit": 5,
            "cursor": page0.json()["next_cursor"],
            "sort_column": "rating",
            "sort_direction": "descending",
        }
    )
    assert _feed_ids(page1) == list(reversed(created_ids))[5:]
    assert page1.json()["has_more"] is False
    assert page1.json()["next_cursor"] is None

    # Сортировка по рейтингу (ascending): вторичный ключ id ASC.
    asc0 = _get_articles(
        {"limit": 5, "sort_column": "rating", "sort_direction": "ascending"}
    )
    assert _feed_ids(asc0) == created_ids[:5]
    assert asc0.json()["has_more"] is True
    asc1 = _get_articles(
        {
            "limit": 5,
            "cursor": asc0.json()["next_cursor"],
            "sort_column": "rating",
            "sort_direction": "ascending",
        }
    )
    assert _feed_ids(asc1) == created_ids[5:]
    assert asc1.json()["has_more"] is False
    assert asc1.json()["next_cursor"] is None
