"""
Этот файл служит для хранения тестов на API-методы пути /articles/{id}: GET и DELETE.
"""

import sys

import requests
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from src.db import scheme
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
    LikeArticleFixture,
)


def test_articles_item_get(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    like_article: LikeArticleFixture,
) -> None:
    _, _, _, _, access_token, _ = add_user()
    author, _, author_nickname, _, author_token, _ = add_user()
    article_id = add_article(author_token)
    # Ставим лайк от читателя, чтобы проверить is_liked=True для него и
    # гарантированное is_liked=False/is_disliked=False для гостя.
    like_article(article_id, access_token)
    endpoint = f"/articles/{article_id}"
    check_endpoint_structure(endpoint, "get")

    expected_article_keys = {
        "creation_date",
        "title",
        "body",
        "author_preview",
        "article_preview",
        "likes",
        "dislikes",
        "rating",
        "comments_count",
        "comments",
        "is_liked",
        "is_disliked",
        "tags",
    }
    expected_author_preview = {
        "username": author,
        "nickname": author_nickname,
        "avatar": "",
        "description": "",
        "is_deleted": False,
    }

    # happy path
    answer = requests.get(
        LOCALHOST + endpoint,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.headers["Content-Type"] == "application/json"
    body = answer.json()
    # Точный состав ключей верхнего уровня гарантирует отсутствие служебного status
    # и любых лишних полей.
    assert set(body) == {"article"}
    article = body["article"]
    assert set(article) == expected_article_keys
    assert type(article["creation_date"]) is int and article["creation_date"] > 0
    assert article["title"] == "test_name"
    assert article["body"] == [{"type": "text", "content": "text"}]
    assert article["article_preview"] == {"text": "test preview", "image": ""}
    assert article["author_preview"] == expected_author_preview
    assert article["likes"] == 1
    assert article["dislikes"] == 0
    assert article["rating"] == 1
    assert article["is_liked"] is True
    assert article["is_disliked"] is False
    assert article["comments_count"] == 0
    assert article["comments"] == []
    assert sorted(article["tags"]) == ["tag1", "tag2"]

    # test unlogged users (запрос без заголовка Authorization)
    guest_answer = requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert_ok(guest_answer)
    assert guest_answer.headers["Content-Type"] == "application/json"
    guest_body = guest_answer.json()
    assert set(guest_body) == {"article"}
    guest_article = guest_body["article"]
    assert set(guest_article) == expected_article_keys
    assert guest_article["creation_date"] == article["creation_date"]
    assert guest_article["title"] == "test_name"
    assert guest_article["body"] == [{"type": "text", "content": "text"}]
    assert guest_article["article_preview"] == {"text": "test preview", "image": ""}
    assert guest_article["author_preview"] == expected_author_preview
    assert guest_article["likes"] == 1
    assert guest_article["dislikes"] == 0
    assert guest_article["rating"] == 1
    assert guest_article["is_liked"] is False
    assert guest_article["is_disliked"] is False
    assert guest_article["comments_count"] == 0
    assert guest_article["comments"] == []
    assert sorted(guest_article["tags"]) == ["tag1", "tag2"]

    # Проверка, что неверный токен не превращает запрос в анонимный.
    answer = requests.get(
        LOCALHOST + endpoint,
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # trying to read a non-existent article
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id + 1}",
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 2")

    # Проверка, что ошибки самого Flask тоже отдаются в формате Problem Details.
    answer = requests.get(
        f"{LOCALHOST}/articles/not_a_number", timeout=REQUEST_TIMEOUT_S
    )
    assert answer.status_code == 404
    assert answer.headers["Content-Type"] == "application/problem+json"
    assert answer.json()["type"] == "about:blank"

    answer = requests.patch(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S)
    assert answer.status_code == 405
    assert answer.headers["Content-Type"] == "application/problem+json"
    assert "GET" in answer.headers["Allow"]


def test_articles_item_delete(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
    like_article: LikeArticleFixture,
) -> None:
    _, _, _, _, author_token, _ = add_user()
    _, _, _, _, other_token, _ = add_user()
    article_id = add_article(author_token)
    kept_article_id = add_article(author_token)
    comment_id = add_comment(other_token, article_id)
    like_article(article_id, other_token)
    endpoint = f"/articles/{article_id}"
    check_endpoint_structure(endpoint, "delete")
    assert_preflight_allows(endpoint, "DELETE")

    # Проверка, что без токена статью не удалить.
    assert_error(
        requests.delete(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что удалить статью может только автор.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "User cannot delete someone else's article")
    assert_ok(requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S))

    # Проверка, что несуществующую статью не удалить.
    answer = requests.delete(
        f"{LOCALHOST}/articles/{kept_article_id + 1}",
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 3")

    # happy path
    assert read_field("/users/me", "rating", author_token) == 1
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что к удалённой статье нельзя обратиться ни одним методом.
    assert_error(
        requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "not-found",
        "Cannot find article with id: 1",
    )
    answer = requests.get(
        f"{LOCALHOST}{endpoint}/data",
        params={"requested_data": "likes"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 1")
    answer = requests.put(
        f"{LOCALHOST}{endpoint}/like",
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 1")
    answer = requests.post(
        f"{LOCALHOST}{endpoint}/comments",
        json={"text": "text", "parent": -1},
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 1")

    # Проверка, что вместе со статьёй скрыты и её комментарии.
    answer = requests.get(
        f"{LOCALHOST}/comments/{comment_id}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 1")
    answer = requests.get(
        f"{LOCALHOST}/comments/{comment_id}/data",
        params={"requested_data": "likes"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 1")

    # Проверка, что комментарий удалённой статьи не удалить отдельно.
    answer = requests.delete(
        f"{LOCALHOST}/comments/{comment_id}",
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find comment with id: 1")

    # Проверка, что статьи нет в ленте, а другая статья автора осталась.
    articles = requests.get(
        LOCALHOST + "/articles/new", timeout=REQUEST_TIMEOUT_S
    ).json()["articles"]
    assert [article["id"] for article in articles] == [kept_article_id]

    # Проверка, что реакции на удалённую статью не входят в рейтинг автора.
    assert read_field("/users/me", "rating", author_token) == 0

    # Проверка, что посторонний не узнает о существовании удалённой статьи.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(other_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "not-found", "Cannot find article with id: 1")

    # Проверка идемпотентности для автора.
    answer = requests.delete(
        LOCALHOST + endpoint,
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)


def test_articles_item_get_deep_comment_tree(
    add_user: AddUserFixture, add_article: AddArticleFixture, db_engine: Engine
) -> None:
    author, _, _, _, author_token, _ = add_user()
    article_id = add_article(author_token)
    depth = 500
    created_ids: list[int] = []

    with Session(db_engine) as db_session:
        parent_id: int | None = None
        for idx in range(depth):
            row = scheme.Comment(
                article_id=article_id,
                author_username=author,
                text=f"reply_{idx}",
                parent_id=parent_id,
                creation_date=2_000_000 + idx,
            )
            db_session.add(row)
            db_session.flush()
            created_ids.append(row.id)
            parent_id = row.id

        # Второй корневой комментарий создан позже по id, но раньше по creation_date.
        earlier_root = scheme.Comment(
            article_id=article_id,
            author_username=author,
            text="earlier_root",
            parent_id=None,
            creation_date=1_000_000,
        )
        db_session.add(earlier_root)
        db_session.flush()
        earlier_root_id = earlier_root.id

        # Два вложенных сиблинга с одинаковой creation_date (tie-breaker по id)
        # и один удалённый комментарий (заглушка без текста и автора).
        sibling_1 = scheme.Comment(
            article_id=article_id,
            author_username=author,
            text="sibling_1",
            parent_id=earlier_root_id,
            creation_date=1_500_000,
        )
        sibling_2 = scheme.Comment(
            article_id=article_id,
            author_username=author,
            text="sibling_2",
            parent_id=earlier_root_id,
            creation_date=1_500_000,
        )
        deleted_child = scheme.Comment(
            article_id=article_id,
            author_username=author,
            text="deleted_child",
            parent_id=earlier_root_id,
            creation_date=1_600_000,
            is_deleted=True,
        )
        db_session.add_all([sibling_1, sibling_2, deleted_child])
        db_session.commit()
        sibling_ids = [sibling_1.id, sibling_2.id, deleted_child.id]

    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    # Стандартный json.loads в Python 3.10 рекурсивен и тратит ~2 фрейма на
    # уровень; повышаем лимит только на стороне тестового клиента для разбора.
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(2000)
    try:
        article_data = answer.json()["article"]
    finally:
        sys.setrecursionlimit(old_limit)
    assert article_data["comments_count"] == depth + 3
    comments = article_data["comments"]
    assert [node["id"] for node in comments] == [earlier_root_id, created_ids[0]]

    early_answers = comments[0]["answers"]
    assert [node["id"] for node in early_answers] == sibling_ids
    assert early_answers[2]["is_deleted"] is True
    assert "text" not in early_answers[2]
    assert "author_preview" not in early_answers[2]
    assert "author_username" not in early_answers[2]

    current = comments[1]
    for level, expected_id in enumerate(created_ids):
        assert current["id"] == expected_id
        expected_parent = -1 if level == 0 else created_ids[level - 1]
        assert current["parent_id"] == expected_parent
        if level == depth - 1:
            assert current["answers"] == []
        else:
            assert len(current["answers"]) == 1
            current = current["answers"][0]


def test_articles_item_get_comment_metadata_and_reactions(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    author, _, author_nickname, _, author_token, _ = add_user()
    _, _, _, _, viewer_token, _ = add_user()
    other, _, other_nickname, _, other_token, _ = add_user()
    article_id = add_article(author_token)

    def post_comment(token: str, text: str, parent: int = -1) -> int:
        response = requests.post(
            f"{LOCALHOST}/articles/{article_id}/comments",
            json={"text": text, "parent": parent},
            headers=auth_headers(token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(response, 201)
        return int(response.json()["id"])

    root_id = post_comment(author_token, "root comment")
    reply_id = post_comment(other_token, "reply comment", parent=root_id)
    deleted_id = post_comment(author_token, "to be deleted", parent=root_id)

    # Проверка, что реакции и удаление комментария отражаются
    # в дереве GET /articles/{id}.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{root_id}/like",
            headers=auth_headers(viewer_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{root_id}/like",
            headers=auth_headers(other_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{reply_id}/dislike",
            headers=auth_headers(viewer_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{deleted_id}/like",
            headers=auth_headers(viewer_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/comments/{deleted_id}",
            headers=auth_headers(author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    expected_root_date = read_field(f"/comments/{root_id}/data", "creation_date")
    expected_reply_date = read_field(f"/comments/{reply_id}/data", "creation_date")

    # Проверка, что авторизованный пользователь получает метаданные
    # и свои флаги реакций.
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id}",
        headers=auth_headers(viewer_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    comments = answer.json()["article"]["comments"]
    assert len(comments) == 1

    root_node = comments[0]
    assert root_node["id"] == root_id
    assert root_node["parent_id"] == -1
    assert root_node["is_deleted"] is False
    assert "author_username" not in root_node
    assert root_node["author_preview"] == {
        "username": author,
        "nickname": author_nickname,
        "avatar": "",
        "description": "",
        "is_deleted": False,
    }
    assert root_node["text"] == "root comment"
    assert root_node["creation_date"] == expected_root_date
    assert root_node["likes"] == 2
    assert root_node["dislikes"] == 0
    assert root_node["rating"] == 2
    assert root_node["is_liked"] is True
    assert root_node["is_disliked"] is False

    answers_list = root_node["answers"]
    assert [node["id"] for node in answers_list] == [reply_id, deleted_id]

    reply_node = answers_list[0]
    assert "author_username" not in reply_node
    assert reply_node["author_preview"] == {
        "username": other,
        "nickname": other_nickname,
        "avatar": "",
        "description": "",
        "is_deleted": False,
    }
    assert reply_node["text"] == "reply comment"
    assert reply_node["creation_date"] == expected_reply_date
    assert reply_node["likes"] == 0
    assert reply_node["dislikes"] == 1
    assert reply_node["rating"] == -1
    assert reply_node["is_liked"] is False
    assert reply_node["is_disliked"] is True

    # Проверка, что удалённый комментарий отдаётся только заглушкой без даты и реакций.
    deleted_node = answers_list[1]
    assert deleted_node == {
        "id": deleted_id,
        "parent_id": root_id,
        "is_deleted": True,
        "answers": [],
    }

    # Проверка, что гость получает счётчики и дату, а is_liked/is_disliked равны False.
    guest_answer = requests.get(
        f"{LOCALHOST}/articles/{article_id}",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(guest_answer)
    guest_root = guest_answer.json()["article"]["comments"][0]
    assert guest_root["creation_date"] == expected_root_date
    assert guest_root["likes"] == 2
    assert guest_root["dislikes"] == 0
    assert guest_root["rating"] == 2
    assert guest_root["is_liked"] is False
    assert guest_root["is_disliked"] is False
    assert guest_root["answers"][0]["is_liked"] is False
    assert guest_root["answers"][0]["is_disliked"] is False
