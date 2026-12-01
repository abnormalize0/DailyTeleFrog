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
    AddArticle,
    AddComment,
    AddUser,
    LikeArticle,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
)


def test_articles_item_get(add_user: AddUser, add_article: AddArticle) -> None:
    _, _, _, _, access_token, _ = add_user()
    author, _, _, _, author_token, _ = add_user()
    article_id = add_article(author_token)
    endpoint = f"/articles/{article_id}"
    check_endpoint_structure(endpoint, "get")

    # happy path
    answer = requests.get(
        LOCALHOST + endpoint,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.headers["Content-Type"] == "application/json"
    article = answer.json()["article"]
    assert "body" in article
    assert "preview" in article
    assert "author_preview" in article
    assert article["author_preview"]["username"] == author
    assert "likes" in article
    assert "dislikes" in article
    assert "is_liked" in article
    assert "is_disliked" in article
    assert "comments_count" in article
    assert "tags" in article
    assert "creation_date" in article

    # Проверка, что тело успешного ответа не содержит служебного статуса.
    assert "status" not in answer.json()

    # test unlogged users (запрос без заголовка Authorization)
    assert_ok(requests.get(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S))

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
    add_user: AddUser,
    add_article: AddArticle,
    add_comment: AddComment,
    like_article: LikeArticle,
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
    page = requests.get(
        LOCALHOST + "/articles", params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
    ).json()["pages"]
    assert [article["id"] for article in page["0"]] == [kept_article_id]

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
    add_user: AddUser, add_article: AddArticle, db_engine: Engine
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
