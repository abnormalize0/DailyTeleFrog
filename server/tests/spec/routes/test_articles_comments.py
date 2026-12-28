"""
Этот файл служит для хранения теста на API-метод POST /articles/{id}/comments.
Требования: REQ-CMT-001, REQ-CMT-007 (decisions/0016, decisions/0032).
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    check_endpoint_structure,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
)


def test_articles_comments_post(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    _, _, _, _, access_token, _ = add_user()
    article_id = add_article(access_token)
    endpoint = f"/articles/{article_id}/comments"
    check_endpoint_structure(endpoint, "post")

    # Проверка, что без токена нельзя оставить комментарий.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "text", "parent": -1},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Публикуем комментарий к статье (включая переносы строк и таб).
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "строка 1\nстрока 2\r\n\tотступ", "parent": -1},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    comment_id = answer.json()["id"]
    assert answer.headers["Location"] == f"/comments/{comment_id}"

    # Публикуем ответ на комментарий.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "text", "parent": comment_id},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    assert "id" in answer.json(), answer.json()

    # Проверка, что оба комментария появились в статье и ответ вложен в родителя.
    article = requests.get(
        f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
    ).json()["article"]
    assert article["comments_count"] == 2
    assert len(article["comments"][0]["answers"]) == 1

    # Проверка, что комментарий предельной длины (2048 символов, включая
    # четырёхбайтовые эмодзи) сохраняется, а длиннее 2048 символов — нет.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "🐸" * 2048, "parent": -1},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "ю" * 2049, "parent": -1},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/text", "detail": "must be at most 2048 characters"}
    ]

    # Проверка, что текст, который выглядит как пустота, отвергается.
    for text in ("", " \t\n", "\u00a0", "\u200b\ufeff", "\u3164"):
        answer = requests.post(
            LOCALHOST + endpoint,
            json={"text": text, "parent": -1},
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
        assert answer.json()["errors"] == [
            {"pointer": "/text", "detail": "must not be blank"}
        ]

    # Попытка ответить на несуществующий комментарий.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"text": "text", "parent": comment_id + 1000},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Cannot find comment with id: 1001")
    assert answer.json()["errors"] == [
        {"pointer": "/parent", "detail": "Cannot find comment with id: 1001"}
    ]

    # Проверка, что к несуществующей статье комментарий не оставить.
    answer = requests.post(
        f"{LOCALHOST}/articles/{article_id + 1}/comments",
        json={"text": "text", "parent": -1},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 2")


def test_articles_comments_post_rejects_parent_from_other_article(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, access_token, _ = add_user()
    article_id = add_article(access_token)
    other_article_id = add_article(access_token)
    foreign_parent_id = add_comment(access_token, other_article_id)

    answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        json={"text": "reply", "parent": foreign_parent_id},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    detail = f"Cannot find comment with id: {foreign_parent_id}"
    assert_error(answer, "validation", detail)
    assert answer.json()["errors"] == [{"pointer": "/parent", "detail": detail}]

    article_answer = requests.get(
        f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
    )
    assert_ok(article_answer)
    article = article_answer.json()["article"]
    assert article["comments_count"] == 0
    assert article["comments"] == []
