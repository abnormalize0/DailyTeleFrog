"""
Этот файл служит для хранения тестов на API-метод публикации статьи (`POST /articles`).
Требования: REQ-ART-001, REQ-ART-002, REQ-ART-010 (decisions/0009, decisions/0032).
"""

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
)

ENDPOINT = "/articles"


def _feed_ids(answer: requests.Response) -> list[int]:
    """Достаёт id статей из успешного ответа ленты."""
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
        requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S).json()[
            "articles"
        ]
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
        requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S).json()[
            "articles"
        ]
    )
    assert articles_after == articles_before

    # Проверка, что пустой тег отвергается, а статья при этом не создаётся.
    articles_before = len(
        requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S).json()[
            "articles"
        ]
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
        requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S).json()[
            "articles"
        ]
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

    articles_before = len(
        _feed_ids(requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S))
    )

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

    articles_after = len(
        _feed_ids(requests.get(LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S))
    )
    assert articles_after == articles_before
