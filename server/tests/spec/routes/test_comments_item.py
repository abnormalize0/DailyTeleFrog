"""
Этот файл служит для хранения тестов на API-методы пути /comments/{id}: GET и DELETE.
Требования: REQ-CMT-002, REQ-CMT-005, REQ-CMT-007
(decisions/0005, decisions/0016, decisions/0029).
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
)


def test_comments_item_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    article_author_username, _, _, _, article_author_token, _ = add_user()
    (
        commenter_username,
        commenter_password,
        commenter_nickname,
        _,
        commenter_token,
        _,
    ) = add_user()
    _, _, _, _, viewer_token, _ = add_user()
    article_id = add_article(article_author_token)

    # Проверка, что переход по заголовку Location из POST /articles/{id}/comments
    # возвращает полный плоский ресурс корневого комментария без answers.
    create_answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        json={"text": "Root comment text", "parent": -1},
        headers=auth_headers(commenter_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(create_answer, 201)
    comment_id = create_answer.json()["id"]
    location = create_answer.headers["Location"]
    assert location == f"/comments/{comment_id}"
    endpoint = location
    check_endpoint_structure(endpoint, "get")

    # Ставим лайк от читателя, чтобы проверить счётчики и флаги реакций.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{comment_id}/like",
            headers=auth_headers(viewer_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что авторизованный читатель получает полный ресурс комментария.
    answer = requests.get(
        LOCALHOST + location,
        headers=auth_headers(viewer_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    data = answer.json()
    assert sorted(data) == [
        "article_id",
        "author_preview",
        "creation_date",
        "dislikes",
        "id",
        "is_deleted",
        "is_disliked",
        "is_liked",
        "likes",
        "parent_id",
        "rating",
        "text",
    ]
    assert data["id"] == comment_id
    assert data["article_id"] == article_id
    assert data["parent_id"] == -1
    assert data["is_deleted"] is False
    assert data["text"] == "Root comment text"
    assert isinstance(data["creation_date"], int)
    assert data["likes"] == 1
    assert data["dislikes"] == 0
    assert data["rating"] == 1
    assert data["is_liked"] is True
    assert data["is_disliked"] is False
    assert data["author_preview"] == {
        "avatar": "",
        "nickname": commenter_nickname,
        "description": "",
        "username": commenter_username,
        "is_deleted": False,
    }

    # Проверка, что гость получает комментарий с is_liked/is_disliked=False.
    answer = requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer)
    guest_data = answer.json()
    assert guest_data["id"] == comment_id
    assert guest_data["text"] == "Root comment text"
    assert guest_data["likes"] == 1
    assert guest_data["rating"] == 1
    assert guest_data["is_liked"] is False
    assert guest_data["is_disliked"] is False

    # Проверка, что у ответа на комментарий parent_id указывает на родителя.
    reply_answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        json={"text": "Reply text", "parent": comment_id},
        headers=auth_headers(article_author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(reply_answer, 201)
    reply_id = reply_answer.json()["id"]
    answer = requests.get(
        LOCALHOST + reply_answer.headers["Location"],
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    reply_data = answer.json()
    assert reply_data["id"] == reply_id
    assert reply_data["article_id"] == article_id
    assert reply_data["parent_id"] == comment_id
    assert reply_data["author_preview"]["username"] == article_author_username

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + endpoint,
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что несуществующий комментарий отдаёт 404.
    answer = requests.get(
        f"{LOCALHOST}/comments/{reply_id + 1}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", f"Cannot find comment with id: {reply_id + 1}")

    # Проверка, что у комментария удалённого автора скрыт author_preview,
    # но сам текст и метаданные сохраняются.
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/users/me",
            json={"password": commenter_password},
            headers=auth_headers(commenter_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    answer = requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer)
    deleted_author_data = answer.json()
    assert deleted_author_data["id"] == comment_id
    assert deleted_author_data["is_deleted"] is False
    assert deleted_author_data["text"] == "Root comment text"
    assert deleted_author_data["author_preview"] == {"is_deleted": True}

    # Проверка, что для удалённого комментария отдаётся обезличенная заглушка
    # с id, article_id, parent_id и is_deleted=True.
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            headers=auth_headers(article_author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    answer = requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer)
    assert answer.json() == {
        "id": comment_id,
        "article_id": article_id,
        "parent_id": -1,
        "is_deleted": True,
    }

    # Проверка, что для комментария удалённой статьи отдаётся 404 (как для
    # активного, так и для удалённого комментария).
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/articles/{article_id}",
            headers=auth_headers(article_author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    for cid in (comment_id, reply_id):
        answer = requests.get(
            f"{LOCALHOST}/comments/{cid}",
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "not-found", f"Cannot find comment with id: {cid}")


def test_comments_item_delete(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, other_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        json={"text": "reply", "parent": comment_id},
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    reply_id = answer.json()["id"]
    endpoint = f"/comments/{comment_id}"
    check_endpoint_structure(endpoint, "delete")
    assert_preflight_allows(endpoint, "DELETE")

    # Проверка, что без токена комментарий не удалить.
    assert_error(
        requests.delete(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что удалить комментарий может только автор статьи.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Only the article author can delete comments")

    # Проверка, что несуществующий комментарий не удалить.
    answer = requests.delete(
        f"{LOCALHOST}/comments/{reply_id + 1}",
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 3")

    # happy path
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что в дереве осталась заглушка без автора и текста, а ответ на месте.
    article = requests.get(
        f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
    ).json()["article"]
    stub = article["comments"][0]
    assert sorted(stub) == ["answers", "id", "is_deleted", "parent_id"]
    assert stub["is_deleted"] is True
    assert stub["answers"][0]["id"] == reply_id
    assert stub["answers"][0]["parent_id"] == comment_id
    assert stub["answers"][0]["text"] == "reply"
    assert stub["answers"][0]["is_deleted"] is False

    # Проверка, что заглушка не входит в число комментариев статьи.
    assert article["comments_count"] == 1

    # Проверка, что по GET /comments/{id} отдаётся структурная заглушка,
    # а по GET /comments/{id}/data — только {"is_deleted": True}.
    answer = requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer)
    assert answer.json() == {
        "id": comment_id,
        "article_id": article_id,
        "parent_id": -1,
        "is_deleted": True,
    }
    answer = requests.get(
        f"{LOCALHOST}{endpoint}/data",
        params={"requested_data": ["likes", "creation_date"]},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json() == {"is_deleted": True}

    # Проверка, что на удалённый комментарий нельзя отреагировать и ответить.
    answer = requests.put(
        f"{LOCALHOST}{endpoint}/like",
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 1")
    answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        json={"text": "text", "parent": comment_id},
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Cannot find comment with id: 1")

    # Проверка идемпотентности.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)


def test_comments_item_delete_hides_from_stranger_and_drops_rating(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, other_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)

    answer = requests.put(
        f"{LOCALHOST}/comments/{comment_id}/like",
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    assert read_field("/users/me", "rating", author_token) == 1

    answer = requests.delete(
        f"{LOCALHOST}/comments/{comment_id}",
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что реакции удалённого комментария исключены из рейтинга автора.
    assert read_field("/users/me", "rating", author_token) == 0

    # Проверка, что посторонний получает 404 (а не 403) при удалении уже удалённого
    # комментария, чтобы не раскрывать сам факт существования комментария.
    answer = requests.delete(
        f"{LOCALHOST}/comments/{comment_id}",
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", f"Cannot find comment with id: {comment_id}")


def test_comments_item_delete_only_article_author(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, article_author_token, _ = add_user()
    _, _, _, _, commenter_token, _ = add_user()
    _, _, _, _, stranger_token, _ = add_user()
    article_id = add_article(article_author_token)
    comment_id = add_comment(commenter_token, article_id)
    endpoint = f"/comments/{comment_id}"

    # Посторонний не может удалить чужой комментарий.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(stranger_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Only the article author can delete comments")

    # Автор самого комментария не может удалить свой комментарий под чужой статьёй.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(commenter_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Only the article author can delete comments")

    # Автор статьи может удалить чужой комментарий под своей статьёй,
    # а повторный вызов остаётся идемпотентным.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(article_author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(article_author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # После удаления автор комментария получает 404, как любой не-автор статьи.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(commenter_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", f"Cannot find comment with id: {comment_id}")
