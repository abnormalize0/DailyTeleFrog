"""
Этот файл служит для хранения теста на API-метод GET /comments/{id}/data.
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


def test_comments_data_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    add_user()
    _, _, _, _, access_token, _ = add_user()
    article_id = add_article(access_token)
    request_data = [
        "likes",
        "dislikes",
        "rating",
        "creation_date",
        "is_liked",
        "is_disliked",
    ]

    comment_id = add_comment(access_token, article_id)
    endpoint = f"/comments/{comment_id}/data"
    check_endpoint_structure(endpoint, "get")

    # Проверка, что авторизованный запрос возвращает все запрошенные поля.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    data = answer.json()
    assert set(data) == set(request_data)

    # Проверка, что одиночный запрос возвращает только запрошенное поле.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": "likes"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json() == {"likes": 0}

    # Проверка, что гость без токена получает данные с is_liked/is_disliked=False.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    data = answer.json()
    assert set(data) == set(request_data)
    assert data["is_liked"] is False
    assert data["is_disliked"] is False

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": request_data},
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что несуществующий комментарий отдаёт 404.
    answer = requests.get(
        f"{LOCALHOST}/comments/{comment_id + 1}/data",
        params={"requested_data": request_data},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 2")

    # Проверка, что 404 не зависит от набора полей: is_liked сам по себе не
    # проверяет существование комментария.
    answer = requests.get(
        f"{LOCALHOST}/comments/{comment_id + 1}/data",
        params={"requested_data": "is_liked"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 2")

    # Проверка, что для удалённого комментария отдаётся только {"is_deleted": True}.
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/comments/{comment_id}",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": ["likes", "creation_date"]},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json() == {"is_deleted": True}

    # Проверка, что для комментария удалённой статьи отдаётся 404.
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/articles/{article_id}",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    answer = requests.get(
        LOCALHOST + endpoint,
        params={"requested_data": "likes"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", f"Cannot find comment with id: {comment_id}")
