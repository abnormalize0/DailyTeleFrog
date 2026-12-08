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
)

ENDPOINT = "/articles"


def _get_articles(
    params: Mapping[str, str | int | Sequence[str | int]],
    headers: dict[str, str] | None = None,
) -> requests.Response:
    return requests.get(
        LOCALHOST + ENDPOINT,
        params=params,
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )


def _page_ids(answer: requests.Response, index: str = "0") -> list[int]:
    """Достаёт id статей страницы из успешного ответа ленты.

    Args:
        answer: ответ GET /articles.
        index: номер страницы.

    Returns:
        Список id статей в порядке выдачи.
    """
    assert_ok(answer)
    return [article["id"] for article in answer.json()["pages"][index]]


def test_articles_post(add_user, add_article) -> None:
    check_endpoint_structure(ENDPOINT, "post")

    _, _, _, _, access_token, _ = add_user()
    article = {
        "title": "test_name",
        "preview": {"type": "image", "data": "ref"},
        "tags": ["tag1", "tag2", "tag3"],
        "body": {"block1": "text"},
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

    # Проверка, что статья действительно доступна по адресу из Location.
    assert_ok(
        requests.get(LOCALHOST + answer.headers["Location"], timeout=REQUEST_TIMEOUT_S)
    )

    # Проверка, что значения предельной длины реально сохраняются: статья длиннее
    # предела TEXT (65 535 байт) помещается в MEDIUMTEXT.
    long_article = {
        "title": "t" * 512,
        "preview": {"data": "p" * 65000},
        "tags": ["т" * 64],
        "body": {"data": "б" * 100000},
    }
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json=long_article,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)

    # Проверка, что предел считается в байтах хранимого вида, а не в символах:
    # 33000 кириллических символов занимают 66000 байт и в TEXT не помещаются.
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={**long_article, "preview": {"data": "п" * 33000}},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"][0]["pointer"] == "/preview"

    # Проверка, что нельзя выставить статье одинаковые теги, в том числе отличающиеся
    # только регистром, и что статья при этом не создаётся.
    articles_before = len(
        requests.get(
            LOCALHOST + ENDPOINT, params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
        ).json()["pages"]["0"]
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
        requests.get(
            LOCALHOST + ENDPOINT, params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
        ).json()["pages"]["0"]
    )
    assert articles_after == articles_before

    # Проверка, что пустой тег отвергается, а статья при этом не создаётся.
    articles_before = len(
        requests.get(
            LOCALHOST + ENDPOINT, params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
        ).json()["pages"]["0"]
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
            {"pointer": "/tags", "detail": "items must not be blank"}
        ]
    articles_after = len(
        requests.get(
            LOCALHOST + ENDPOINT, params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
        ).json()["pages"]["0"]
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

    # Проверка, что многострочный текст в body и preview с \n/\r/\t принимается,
    # а вложенный NUL-байт в ключе словаря body отклоняется с 422.
    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={
            "title": "Многострочный контент",
            "preview": {"text": "строка 1\n\tстрока 2"},
            "body": {"block1": "абзац 1\r\n\tабзац 2"},
        },
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)

    answer = requests.post(
        LOCALHOST + ENDPOINT,
        json={**article, "body": {"bad\x00key": "value"}},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/body", "detail": "must be valid Unicode text"}
    ]


def test_articles_get(add_user, add_article, like_article) -> None:
    check_endpoint_structure(ENDPOINT, "get")

    username, _, _, _, access_token, _ = add_user()
    username2, _, _, _, access_token2, _ = add_user()
    _, _, _, _, liker_token, _ = add_user()
    headers = auth_headers(access_token)

    article_1 = add_article(
        access_token, tags=["tag1", "tag2"], preview={"type": "text", "data": "text1"}
    )
    article_2 = add_article(
        access_token, tags=["tag2", "tag3"], preview={"type": "text", "data": "text2"}
    )
    like_article(article_2, access_token2)

    article_3 = add_article(
        access_token, tags=["tag1", "tag4"], preview={"type": "text", "data": "text3"}
    )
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

    # Проверка, что ограничения indexes (minimum и maxItems) отдаются в OpenAPI.
    assert get_params["indexes"]["items"]["minimum"] == 0
    assert get_params["indexes"]["maxItems"] == 10

    # Проверка, что отрицательные indexes отклоняются с 422 до обращения к БД
    # (даже с невалидным токеном возвращается 422, а не 401).
    for bad_indexes in (-1, -2, [0, -1]):
        answer = requests.get(
            LOCALHOST + ENDPOINT,
            params={"indexes": bad_indexes},
            headers=auth_headers("bogus_token"),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/indexes", "detail": "items must be at least 0"}
        ]

    # Проверка, что более 10 элементов в indexes (включая повторы) отклоняются с 422.
    for too_many_indexes in (list(range(11)), [0] * 11):
        answer = requests.get(
            LOCALHOST + ENDPOINT,
            params={"indexes": too_many_indexes},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/indexes", "detail": "must contain at most 10 items"}
        ]

    # Проверка, что ровно 10 элементов в indexes (включая повторы) принимаются успешно.
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"indexes": list(range(10))},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert set(answer.json()["pages"].keys()) == {str(i) for i in range(10)}

    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"indexes": [0] * 10},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert set(answer.json()["pages"].keys()) == {"0"}

    # invalid sort_column / sort_direction values
    answer = _get_articles({"indexes": 0, "sort_column": "bogus_column"}, headers)
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {
            "pointer": "/sort_column",
            "detail": "must be one of ['creation_date', 'rating']",
        }
    ]

    answer = _get_articles({"indexes": 0, "sort_direction": "sideways"}, headers)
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
        answer = _get_articles({"indexes": 0, **extra_params}, headers)
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": pointer, "detail": "must not be repeated"}
        ]

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"indexes": 0},
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # happy path: sort by rating, descending
    answer = _get_articles(
        {
            "indexes": 0,
            "sort_column": "rating",
            "sort_direction": "descending",
        },
        headers,
    )
    assert _page_ids(answer) == [article_3, article_2, article_1]
    page = answer.json()["pages"]["0"]
    for article in page:
        assert "preview_content" in article
        assert "tags" in article
        assert "creation_date" in article
        assert "author_preview" in article
        assert "likes" in article
        assert "dislikes" in article
        assert "rating" in article
        assert "comments_count" in article
        assert "is_liked" in article
        assert "is_disliked" in article
    assert page[0]["author_preview"]["username"] == username

    # sort by rating, ascending
    answer = _get_articles(
        {
            "indexes": 0,
            "sort_column": "rating",
            "sort_direction": "ascending",
        },
        headers,
    )
    assert _page_ids(answer) == [article_1, article_2, article_3]

    # sort by creation_date, descending (default)
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"indexes": 0},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert _page_ids(answer) == [article_3, article_2, article_1]

    # sort by creation_date, ascending
    answer = _get_articles(
        {
            "indexes": 0,
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        },
        headers,
    )
    assert _page_ids(answer) == [article_1, article_2, article_3]

    # include_tags: only articles having ALL requested tags
    answer = _get_articles({"indexes": 0, "include_tags": ["tag1", "tag4"]}, headers)
    assert _page_ids(answer) == [article_3]

    # include_tags: дубликаты по регистру и диакритике не ломают выборку.
    answer = _get_articles({"indexes": 0, "include_tags": ["Tag1", "tag1"]}, headers)
    assert _page_ids(answer) == [article_3, article_1]

    # exclude_tags
    answer = _get_articles(
        {
            "indexes": 0,
            "sort_column": "creation_date",
            "sort_direction": "ascending",
            "exclude_tags": "tag4",
        },
        headers,
    )
    assert _page_ids(answer) == [article_1, article_2]

    # include_authors / exclude_authors
    answer = _get_articles({"indexes": 0, "include_authors": username2}, headers)
    assert _page_ids(answer) == []

    answer = _get_articles({"indexes": 0, "exclude_authors": username}, headers)
    assert _page_ids(answer) == []

    # bounds on rating
    answer = _get_articles(
        {
            "indexes": 0,
            "sort_column": "rating",
            "sort_direction": "descending",
            "lower_rating": 0,
        },
        headers,
    )
    assert _page_ids(answer) == [article_3, article_2]

    # blacklist: blocked authors are always excluded
    answer = requests.put(
        f"{LOCALHOST}/users/{username2}/blacklist",
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    article_4 = add_article(
        access_token2, tags=["tag5"], preview={"type": "text", "data": "text4"}
    )
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"indexes": 0},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert article_4 not in _page_ids(answer)

    # subscriptions: include_nonsub=false restricts to subscribed tags/authors
    answer = requests.put(
        LOCALHOST + "/tags/subscription",
        params={"tag": "tag4"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = _get_articles({"indexes": 0, "include_nonsub": "false"}, headers)
    assert _page_ids(answer) == [article_3]

    # unlogged users can browse pages too (запрос без заголовка Authorization)
    answer = requests.get(
        LOCALHOST + ENDPOINT, params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
    )
    assert article_4 in _page_ids(answer)

    # pagination across multiple indexes
    _, _, _, _, access_token3, _ = add_user()
    paginated_ids = []
    for i in range(7):
        paginated_ids.append(
            add_article(
                access_token3,
                tags=["pagination_tag"],
                preview={"type": "text", "data": f"page_text_{i}"},
            )
        )
    answer = _get_articles(
        {
            "indexes": [0, 1],
            "include_tags": "pagination_tag",
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        }
    )
    assert _page_ids(answer, "0") == paginated_ids[:5]
    assert _page_ids(answer, "1") == paginated_ids[5:]

    # Проверка, что дубликаты в indexes в пределах лимита тихо дедуплицируются.
    answer = _get_articles(
        {
            "indexes": [0, 0, 1],
            "include_tags": "pagination_tag",
            "sort_column": "creation_date",
            "sort_direction": "ascending",
        }
    )
    assert _page_ids(answer, "0") == paginated_ids[:5]
    assert _page_ids(answer, "1") == paginated_ids[5:]
    assert set(answer.json()["pages"].keys()) == {"0", "1"}

    yo_article = add_article(
        access_token, tags=["ёж"], preview={"type": "text", "data": "yo"}
    )
    answer = _get_articles({"indexes": 0, "include_tags": ["ёж", "еж"]}, headers)
    assert _page_ids(answer) == [yo_article]


def test_articles_get_deleted_author_filters(add_user, add_article) -> None:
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
    answer = _get_articles({"indexes": 0})
    assert_ok(answer)
    page = answer.json()["pages"]["0"]
    articles_by_id = {item["id"]: item for item in page}
    assert deleted_article in articles_by_id
    assert active_article in articles_by_id
    assert articles_by_id[deleted_article]["author_preview"] == {"is_deleted": True}

    assert (
        _page_ids(_get_articles({"indexes": 0, "include_authors": deleted_username}))
        == []
    )
    assert (
        _page_ids(
            _get_articles({"indexes": 0, "include_authors": deleted_username.upper()})
        )
        == []
    )
    assert _page_ids(
        _get_articles(
            {"indexes": 0, "include_authors": [deleted_username, active_username]}
        )
    ) == [active_article]

    for excluded in (deleted_username, deleted_username.upper()):
        ids = _page_ids(_get_articles({"indexes": 0, "exclude_authors": excluded}))
        assert deleted_article in ids
        assert active_article in ids

    ids = _page_ids(
        _get_articles(
            {"indexes": 0, "exclude_authors": [deleted_username, active_username]}
        )
    )
    assert deleted_article in ids
    assert active_article not in ids


def test_articles_get_filter_lists_max_items(add_user, add_article) -> None:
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
            answer = _get_articles({"indexes": 0, field: values})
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

    answer = _get_articles({"indexes": 0, "include_tags": tags})
    assert article_id in _page_ids(answer)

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
            "indexes": 0,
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
    assert article_id in _page_ids(answer)


def test_articles_post_rejects_deeply_nested_json(add_user) -> None:
    """Глубоко вложенный JSON в body должен возвращать 422, а не 500 RecursionError."""
    _, _, _, _, access_token, _ = add_user()
    headers = {**auth_headers(access_token), "Content-Type": "application/json"}

    for depth in (100, 500, 1500):
        nested = '{"a":' * depth + "1" + "}" * depth
        payload = '{"title":"nested","body":' + nested + ',"preview":{"p":1}}'
        answer = requests.post(
            LOCALHOST + ENDPOINT,
            data=payload.encode("utf-8"),
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")


def test_articles_post_rejects_non_finite_floats(add_user) -> None:
    """NaN/Infinity/-Infinity в body и preview должны отклоняться с 422."""
    _, _, _, _, access_token, _ = add_user()
    headers = {**auth_headers(access_token), "Content-Type": "application/json"}

    articles_before = len(_page_ids(_get_articles({"indexes": 0})))

    for token in ("NaN", "Infinity", "-Infinity"):
        for field in ("body", "preview"):
            body_json = f'{{"val": [{token}]}}' if field == "body" else '{"ok": 1}'
            preview_json = f'{{"val": {token}}}' if field == "preview" else '{"ok": 1}'
            payload = (
                f'{{"title": "nan_test", "body": {body_json}, '
                f'"preview": {preview_json}}}'
            )
            answer = requests.post(
                LOCALHOST + ENDPOINT,
                data=payload.encode("utf-8"),
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(answer, "validation", "Wrong request parameters structure")
            assert answer.json()["errors"] == [
                {"pointer": f"/{field}", "detail": "must not contain NaN or Infinity"}
            ]

    articles_after = len(_page_ids(_get_articles({"indexes": 0})))
    assert articles_after == articles_before


def test_articles_get_stable_pagination_with_equal_ratings_and_sparse_indexes(
    add_user, add_article
) -> None:
    """Страницы при равных рейтингах стабильны по Article.id, разреженные работают."""
    _, _, _, _, author_token, _ = add_user()
    # Все 7 статей имеют одинаковый рейтинг 0; размер страницы = 5.
    created_ids = [add_article(author_token) for _ in range(7)]

    # Сортировка по рейтингу (descending): вторичный ключ id DESC.
    page0 = _page_ids(
        _get_articles(
            {"indexes": 0, "sort_column": "rating", "sort_direction": "descending"}
        ),
        "0",
    )
    page1 = _page_ids(
        _get_articles(
            {"indexes": 1, "sort_column": "rating", "sort_direction": "descending"}
        ),
        "1",
    )
    expected_desc = list(reversed(created_ids))
    assert page0 == expected_desc[:5]
    assert page1 == expected_desc[5:]

    # Смежные страницы [0, 1] в одном запросе совпадают с раздельными запросами.
    combined = _get_articles(
        {"indexes": [0, 1], "sort_column": "rating", "sort_direction": "descending"}
    )
    assert _page_ids(combined, "0") == page0
    assert _page_ids(combined, "1") == page1

    # Сортировка по рейтингу (ascending): вторичный ключ id ASC.
    asc_combined = _get_articles(
        {"indexes": [0, 1], "sort_column": "rating", "sort_direction": "ascending"}
    )
    assert _page_ids(asc_combined, "0") == created_ids[:5]
    assert _page_ids(asc_combined, "1") == created_ids[5:]

    # Разреженные индексы [0, 1000] и индекс за пределом BIGINT UNSIGNED MySQL.
    huge_index = "99999999999999999999"
    sparse = _get_articles(
        {
            "indexes": [0, 1000, huge_index],
            "sort_column": "rating",
            "sort_direction": "descending",
        }
    )
    assert _page_ids(sparse, "0") == expected_desc[:5]
    assert _page_ids(sparse, "1000") == []
    assert _page_ids(sparse, huge_index) == []
