"""
Этот файл служит для хранения тестов на API-методы пути /articles/{id}: GET и DELETE.
Требования: REQ-ART-003, REQ-ART-008, REQ-ART-010, REQ-CMT-004
(decisions/0005, decisions/0016).
"""

import sys

import requests
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.db import scheme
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
    assert [node["id"] for node in comments] == [created_ids[0], earlier_root_id]

    early_answers = comments[1]["answers"]
    assert [node["id"] for node in early_answers] == list(reversed(sibling_ids))
    assert early_answers[0]["is_deleted"] is True
    assert "text" not in early_answers[0]
    assert "author_preview" not in early_answers[0]
    assert "author_username" not in early_answers[0]

    current = comments[0]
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
    assert [node["id"] for node in answers_list] == [deleted_id, reply_id]

    # Проверка, что удалённый комментарий отдаётся только заглушкой без даты и реакций.
    deleted_node = answers_list[0]
    assert deleted_node == {
        "id": deleted_id,
        "parent_id": root_id,
        "is_deleted": True,
        "answers": [],
    }

    reply_node = answers_list[1]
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
    assert guest_root["answers"][1]["is_liked"] is False
    assert guest_root["answers"][1]["is_disliked"] is False


def test_articles_item_get_comments_sort_rating_and_newest(
    add_user: AddUserFixture, add_article: AddArticleFixture, db_engine: Engine
) -> None:
    """REQ-ART-003, REQ-CMT-004 (AC-01, AC-02, AC-05): сквозная проверка
    сортировки дерева комментариев по rating (по умолчанию и явно) и newest,
    включая многоуровневые ответы, ничьи, мягко удалённую заглушку с прежними
    реакциями, игнор-лист, гостя и статью только с удалёнными заглушками.
    """
    _, _, _, _, author_token, _ = add_user()
    commenter, _, _, _, commenter_token, _ = add_user()
    _, _, _, _, voter1_token, _ = add_user()
    _, _, _, _, voter2_token, _ = add_user()
    _, _, _, _, voter3_token, _ = add_user()

    article_id = add_article(author_token)
    stubs_article_id = add_article(author_token)

    with Session(db_engine) as db_session:
        root_d = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="D",
            parent_id=None,
            creation_date=500,
        )
        root_a = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="A",
            parent_id=None,
            creation_date=1000,
        )
        root_b = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="B",
            parent_id=None,
            creation_date=2000,
        )
        root_c = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="C",
            parent_id=None,
            creation_date=3000,
        )
        db_session.add_all([root_d, root_a, root_b, root_c])
        db_session.flush()

        # Свежий ответ внутри старой ветки D не должен поднимать D в newest.
        fresh_in_d = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="fresh_in_D",
            parent_id=root_d.id,
            creation_date=9000,
        )
        ans_n = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="N",
            parent_id=root_b.id,
            creation_date=500,
        )
        ans_x = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="X",
            parent_id=root_b.id,
            creation_date=1000,
        )
        ans_z = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="Z",
            parent_id=root_b.id,
            creation_date=1500,
        )
        ans_p = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="P",
            parent_id=root_b.id,
            creation_date=2000,
        )
        db_session.add_all([fresh_in_d, ans_n, ans_x, ans_z, ans_p])
        db_session.flush()

        # Ответы под удалённой заглушкой X (X1 новее с -1, X2 старее с +2)
        # и пара ничьих по дате под A (tie_1, tie_2 -> id DESC).
        ans_x1 = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="X1",
            parent_id=ans_x.id,
            creation_date=2200,
        )
        ans_x2 = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="X2",
            parent_id=ans_x.id,
            creation_date=2100,
        )
        tie_1 = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="tie_1",
            parent_id=root_a.id,
            creation_date=4000,
        )
        tie_2 = scheme.Comment(
            article_id=article_id,
            author_username=commenter,
            text="tie_2",
            parent_id=root_a.id,
            creation_date=4000,
        )
        # Вторая статья: только мягко удалённые комментарии.
        stub_d1 = scheme.Comment(
            article_id=stubs_article_id,
            author_username=commenter,
            text="D1",
            parent_id=None,
            creation_date=1000,
            is_deleted=True,
        )
        stub_d2 = scheme.Comment(
            article_id=stubs_article_id,
            author_username=commenter,
            text="D2",
            parent_id=None,
            creation_date=2000,
            is_deleted=True,
        )
        db_session.add_all([ans_x1, ans_x2, tie_1, tie_2, stub_d1, stub_d2])
        db_session.flush()
        stub_d2_a = scheme.Comment(
            article_id=stubs_article_id,
            author_username=commenter,
            text="D2_a",
            parent_id=stub_d2.id,
            creation_date=2100,
            is_deleted=True,
        )
        stub_d2_b = scheme.Comment(
            article_id=stubs_article_id,
            author_username=commenter,
            text="D2_b",
            parent_id=stub_d2.id,
            creation_date=2200,
            is_deleted=True,
        )
        db_session.add_all([stub_d2_a, stub_d2_b])
        db_session.commit()

        ids = {
            "A": root_a.id,
            "B": root_b.id,
            "C": root_c.id,
            "D": root_d.id,
            "P": ans_p.id,
            "X": ans_x.id,
            "Z": ans_z.id,
            "N": ans_n.id,
            "X1": ans_x1.id,
            "X2": ans_x2.id,
            "tie_1": tie_1.id,
            "tie_2": tie_2.id,
            "D1": stub_d1.id,
            "D2": stub_d2.id,
            "D2_a": stub_d2_a.id,
            "D2_b": stub_d2_b.id,
        }

    # Ставим реакции через API, затем мягко удаляем X автором статьи.
    for token in (voter1_token, voter2_token):
        assert_ok(
            requests.put(
                f"{LOCALHOST}/comments/{ids['A']}/like",
                headers=auth_headers(token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
        assert_ok(
            requests.put(
                f"{LOCALHOST}/comments/{ids['B']}/like",
                headers=auth_headers(token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
        assert_ok(
            requests.put(
                f"{LOCALHOST}/comments/{ids['X2']}/like",
                headers=auth_headers(token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{ids['D']}/dislike",
            headers=auth_headers(voter1_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{ids['P']}/like",
            headers=auth_headers(voter1_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    for token in (voter1_token, voter2_token, voter3_token):
        assert_ok(
            requests.put(
                f"{LOCALHOST}/comments/{ids['X']}/like",
                headers=auth_headers(token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{ids['N']}/dislike",
            headers=auth_headers(voter1_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/comments/{ids['X1']}/dislike",
            headers=auth_headers(voter1_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/comments/{ids['X']}",
            headers=auth_headers(author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Добавляем автора комментариев в чёрный список voter1: прямой GET /articles/{id}
    # не скрывает комментарии и сохраняет сортировку (REQ-ART-003, REQ-CMT-007).
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{commenter}/blacklist",
            headers=auth_headers(voter1_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что default и ?comments_sort=rating дают одинаковый порядок для
    # авторизованного читателя (включая игнор-лист) и гостя.
    for params, headers, expect_liked in (
        (None, auth_headers(voter1_token), True),
        ({"comments_sort": "rating"}, auth_headers(voter1_token), True),
        ({"comments_sort": "rating"}, None, False),
    ):
        resp = requests.get(
            f"{LOCALHOST}/articles/{article_id}",
            params=params,
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(resp)
        art = resp.json()["article"]
        # 13 комментариев всего минус 1 удалённый X = 12 активных.
        assert art["comments_count"] == 12
        roots = art["comments"]
        assert [n["id"] for n in roots] == [ids["B"], ids["A"], ids["C"], ids["D"]]
        assert roots[0]["is_liked"] is expect_liked
        assert roots[0]["is_disliked"] is False

        b_answers = roots[0]["answers"]
        assert [n["id"] for n in b_answers] == [ids["P"], ids["Z"], ids["X"], ids["N"]]
        x_node = b_answers[2]
        assert set(x_node.keys()) == {"id", "parent_id", "is_deleted", "answers"}
        assert x_node["is_deleted"] is True
        assert [n["id"] for n in x_node["answers"]] == [ids["X2"], ids["X1"]]

        a_answers = roots[1]["answers"]
        assert [n["id"] for n in a_answers] == [ids["tie_2"], ids["tie_1"]]

    # Проверка, что ?comments_sort=newest сортирует все уровни по
    # creation_date DESC, id DESC без поднятия ветки D свежим ответом.
    for headers, expect_liked in (
        (auth_headers(voter1_token), True),
        (None, False),
    ):
        resp_newest = requests.get(
            f"{LOCALHOST}/articles/{article_id}",
            params={"comments_sort": "newest"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(resp_newest)
        art_newest = resp_newest.json()["article"]
        assert art_newest["comments_count"] == 12
        roots_newest = art_newest["comments"]
        assert [n["id"] for n in roots_newest] == [
            ids["C"],
            ids["B"],
            ids["A"],
            ids["D"],
        ]
        assert roots_newest[1]["is_liked"] is expect_liked
        b_newest = roots_newest[1]["answers"]
        assert [n["id"] for n in b_newest] == [ids["P"], ids["Z"], ids["X"], ids["N"]]
        assert [n["id"] for n in b_newest[2]["answers"]] == [ids["X1"], ids["X2"]]
        assert [n["id"] for n in roots_newest[2]["answers"]] == [
            ids["tie_2"],
            ids["tie_1"],
        ]

    # Проверка статьи только из мягко удалённых комментариев.
    for params in (None, {"comments_sort": "newest"}):
        resp_stubs = requests.get(
            f"{LOCALHOST}/articles/{stubs_article_id}",
            params=params,
            headers=auth_headers(commenter_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(resp_stubs)
        stubs_art = resp_stubs.json()["article"]
        assert stubs_art["comments_count"] == 0
        stub_roots = stubs_art["comments"]
        assert [n["id"] for n in stub_roots] == [ids["D2"], ids["D1"]]
        assert [n["id"] for n in stub_roots[0]["answers"]] == [
            ids["D2_b"],
            ids["D2_a"],
        ]


def test_articles_item_get_comments_sort_validation_and_priority(
    add_user: AddUserFixture, add_article: AddArticleFixture
) -> None:
    """REQ-ART-003 (AC-03, AC-05): валидация query-параметра comments_sort и
    тела запроса (422 /errors/validation), а также приоритет 422 > 401 > 404.
    """
    _, _, _, _, author_token, _ = add_user()
    article_id = add_article(author_token)
    missing_id = article_id + 100

    # Проверка всех негативных кейсов валидации из Scenario Outline REQ-ART-003,
    # включая приоритет 422 до 401 (невалидный токен) и 404 (несуществующая статья).
    invalid_cases = [
        (
            "comments_sort=oldest",
            None,
            None,
            "/comments_sort",
            "must be one of ['rating', 'newest']",
        ),
        (
            "comments_sort=RATING",
            None,
            None,
            "/comments_sort",
            "must be one of ['rating', 'newest']",
        ),
        (
            "comments_sort=",
            None,
            None,
            "/comments_sort",
            "must be one of ['rating', 'newest']",
        ),
        (
            "comments_sort=rating&comments_sort=newest",
            None,
            None,
            "/comments_sort",
            "must not be repeated",
        ),
        ("unknown=1", None, None, "/unknown", "unknown field"),
        ("", {"a": 1}, None, "/a", "unknown field"),
        ("", None, b'"raw"', "", "request body is not allowed"),
    ]
    for (
        query_str,
        json_body,
        raw_body,
        expected_pointer,
        expected_detail,
    ) in invalid_cases:
        url = f"{LOCALHOST}/articles/{missing_id}"
        if query_str:
            url = f"{url}?{query_str}"
        resp = requests.get(
            url,
            json=json_body,
            data=raw_body,
            headers=auth_headers("bogus_token"),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(
            resp,
            "validation",
            "Wrong request parameters structure",
            errors=[{"pointer": expected_pointer, "detail": expected_detail}],
        )

    # Проверка, что при валидном comments_sort срабатывает 401 (приоритет 401 > 404).
    resp_401 = requests.get(
        f"{LOCALHOST}/articles/{missing_id}",
        params={"comments_sort": "newest"},
        headers=auth_headers("bogus_token"),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(resp_401, "invalid-token", "Missing or invalid token")

    # Проверка, что при валидном comments_sort и отсутствующей статье возвращается 404.
    resp_404 = requests.get(
        f"{LOCALHOST}/articles/{missing_id}",
        params={"comments_sort": "newest"},
        headers=auth_headers(author_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(resp_404, "not-found", f"Cannot find article with id: {missing_id}")
