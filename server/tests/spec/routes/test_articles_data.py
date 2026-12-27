"""
Этот файл служит для хранения теста на API-метод GET /articles/{id}/data.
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
    AddUserFixture,
    LikeArticleFixture,
)


def test_articles_data_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    _, _, _, _, access_token, _ = add_user()
    _, _, _, _, viewer_token, _ = add_user()
    article_id = add_article(access_token)
    # Ставим лайк от читателя, чтобы проверить is_liked=True для него и
    # гарантированное is_liked=False/is_disliked=False для гостя.
    like_article(article_id, viewer_token)
    endpoint = f"/articles/{article_id}/data"
    check_endpoint_structure(endpoint, "get")
    request_data = [
        "likes",
        "dislikes",
        "rating",
        "comments_count",
        "creation_date",
        "tags",
        "is_liked",
        "is_disliked",
    ]
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        headers=auth_headers(viewer_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    data = answer.json()
    assert set(data) == set(request_data)
    assert data["likes"] == 1
    assert data["dislikes"] == 0
    assert data["rating"] == 1
    assert data["comments_count"] == 0
    assert type(data["creation_date"]) is int and data["creation_date"] > 0
    assert sorted(data["tags"]) == ["tag1", "tag2"]
    assert data["is_liked"] is True
    assert data["is_disliked"] is False

    # Проверка, что OpenAPI /articles/{article_id}/data содержит "tags".
    openapi_answer = requests.get(
        f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S
    )
    assert_ok(openapi_answer)
    params = openapi_answer.json()["paths"]["/articles/{article_id}/data"]["get"][
        "parameters"
    ]
    requested_data_schema = next(
        param["schema"] for param in params if param["name"] == "requested_data"
    )
    assert "tags" in requested_data_schema["items"]["enum"]

    # Проверка, что одиночный запрос requested_data=tags возвращает только поле tags.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": "tags"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    body = answer.json()
    assert set(body) == {"tags"}
    assert sorted(body["tags"]) == ["tag1", "tag2"]

    # test unlogged users (запрос без заголовка Authorization)
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    guest_data = answer.json()
    assert set(guest_data) == set(request_data)
    assert guest_data["likes"] == 1
    assert guest_data["dislikes"] == 0
    assert guest_data["rating"] == 1
    assert guest_data["comments_count"] == 0
    assert guest_data["creation_date"] == data["creation_date"]
    assert sorted(guest_data["tags"]) == ["tag1", "tag2"]
    assert guest_data["is_liked"] is False
    assert guest_data["is_disliked"] is False

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # trying to read a non-existent article
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id + 1}/data",
        params={"requested_data": request_data},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 2")

    # Проверка, что 404 не зависит от набора полей: is_liked сам по себе не
    # проверяет существование статьи.
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id + 1}/data",
        params={"requested_data": "is_liked"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 2")

    # Проверка, что для статьи без тегов возвращается пустой список.
    article_id_no_tags = add_article(access_token, tags=[])
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id_no_tags}/data",
        params={"requested_data": "tags"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json() == {"tags": []}
