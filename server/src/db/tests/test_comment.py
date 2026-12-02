"""
Этот файл служит для хранения unit-тестов src/db/comment.py: сборки дерева
комментариев (без БД) и добавления, удаления и реакций на настоящей MySQL.
"""

from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy.orm import Session

from src.db import article, comment, scheme
from src.request_status import ErrorType, Status
from src.tests.helpers import assert_error_status


def _row(
    id: int, parent_id: int | None = None, is_deleted: bool = False
) -> comment._CommentRow:
    """Строит заменитель строки из comment.from_article: дереву нужны только поля.

    Args:
        id: id комментария.
        parent_id: id родителя или `None` для верхнего уровня.
        is_deleted: удалён ли комментарий.

    Returns:
        Объект с теми же атрибутами, что и строка запроса.
    """
    return cast(
        comment._CommentRow,
        SimpleNamespace(
            id=id,
            parent_id=parent_id,
            is_deleted=is_deleted,
            author_username="frog",
            text=f"text {id}",
        ),
    )


def test_tree_node_top_level_uses_minus_one() -> None:
    assert comment._tree_node(_row(1), [_row(1)]) == {
        "id": 1,
        "parent_id": -1,
        "is_deleted": False,
        "answers": [],
        "author_username": "frog",
        "text": "text 1",
    }


def test_tree_node_deleted_is_stub_with_answers() -> None:
    rows = [_row(1, is_deleted=True), _row(2, parent_id=1)]

    node = comment._tree_node(rows[0], rows)

    assert "text" not in node
    assert "author_username" not in node
    answers_list = node["answers"]
    assert isinstance(answers_list, list)
    assert [answer["id"] for answer in answers_list] == [2]


def test_answers_are_nested() -> None:
    rows = [_row(1), _row(2, parent_id=1), _row(3, parent_id=2), _row(4, parent_id=1)]

    tree = comment.answers(1, rows)

    assert [node["id"] for node in tree] == [2, 4]
    answers_list = tree[0]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [3]
    assert tree[1]["answers"] == []


def test_from_article_returns_only_this_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    other_id = article.post(session, "t", {}, "author", {})
    _, parent = comment.add(session, article_id, -1, "parent", "author")
    assert parent is not None
    _, answer = comment.add(session, article_id, parent, "answer", "author")
    comment.add(session, other_id, -1, "other", "author")

    _, tree = comment.from_article(session, article_id)

    assert [node["id"] for node in tree] == [parent]
    answers_list = tree[0]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [answer]


def test_add_rejects_parent_from_other_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    other_id = article.post(session, "t", {}, "author", {})
    _, foreign_parent = comment.add(session, other_id, -1, "text", "author")
    assert foreign_parent is not None

    status, comment_id = comment.add(
        session, article_id, foreign_parent, "text", "author"
    )

    assert_error_status(
        status,
        ErrorType.InvalidParameters,
        f"Cannot find comment with id: {foreign_parent}",
    )
    assert status.errors == [
        {
            "pointer": "/parent",
            "detail": f"Cannot find comment with id: {foreign_parent}",
        }
    ]
    assert comment_id is None


def test_add_rejects_deleted_parent(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    _, parent = comment.add(session, article_id, -1, "text", "author")
    assert parent is not None
    comment.delete(session, parent, "author")

    status, _ = comment.add(session, article_id, parent, "text", "author")

    assert_error_status(
        status, ErrorType.InvalidParameters, f"Cannot find comment with id: {parent}"
    )
    assert status.errors == [
        {"pointer": "/parent", "detail": f"Cannot find comment with id: {parent}"}
    ]


def test_delete_errors_and_idempotency(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(session, "t", {}, "author", {})
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    assert_error_status(
        comment.delete(session, comment_id, "reader"),
        ErrorType.Forbidden,
        "User cannot delete someone else's comment",
    )
    assert not comment.delete(session, comment_id, "author").is_error
    assert not comment.delete(session, comment_id, "author").is_error
    assert comment.is_deleted(session, comment_id)


def test_comment_of_deleted_article_is_hidden_not_stub(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    article.delete(session, article_id, "author")

    assert comment.is_comment_not_exist(session, comment_id)
    assert not comment.is_deleted(session, comment_id)
    assert_error_status(
        comment.delete(session, comment_id, "author"),
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )


def test_like_replaces_dislike(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(session, "t", {}, "author", {})
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    comment.dislike(session, comment_id, "reader")
    assert comment.rating(session, comment_id)[1] == -1

    comment.like(session, comment_id, "reader")
    assert comment.rating(session, comment_id)[1] == 1


def test_is_liked_of_unknown_comment_is_false(session: Session) -> None:
    assert comment.is_liked(session, 0, "reader")[1] is False
    assert comment.is_disliked(session, 0, "reader")[1] is False


def test_own_comment_reactions_are_forbidden(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    for react in (comment.like, comment.dislike):
        assert_error_status(
            react(session, comment_id, "author"),
            ErrorType.Forbidden,
            "User cannot like or dislike their own comment",
        )
    assert comment.rating(session, comment_id)[1] == 0


@pytest.mark.parametrize(
    "react",
    [comment.like, comment.dislike, comment.remove_like, comment.remove_dislike],
)
def test_reactions_on_unknown_comment(
    session: Session, react: Callable[[Session, int, str], Status]
) -> None:
    assert_error_status(
        react(session, 0, "reader"),
        ErrorType.NotFound,
        "Cannot find comment with id: 0",
    )


@pytest.mark.parametrize(
    "getter",
    [
        comment.likes_count,
        comment.dislikes_count,
        comment.rating,
        comment.creation_date,
    ],
)
def test_reads_of_unknown_comment(
    session: Session, getter: Callable[[Session, int], tuple[Status, object]]
) -> None:
    status, value = getter(session, 0)

    assert_error_status(status, ErrorType.NotFound, "Cannot find comment with id: 0")
    assert value is None


def test_username_case_insensitive_ownership(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("reader")
    article_id = article.post(session, "t", {}, "frog", {})
    status, comment_id = comment.add(session, article_id, -1, "text", "FROG")
    assert not status.is_error
    assert comment_id is not None

    comment_row = session.get(scheme.Comment, comment_id)
    assert comment_row is not None
    assert comment_row.author_username == "frog"
    assert comment.is_liked(session, comment_id, None)[1] is False
    assert comment.is_disliked(session, comment_id, None)[1] is False

    for react in (comment.like, comment.dislike):
        assert_error_status(
            react(session, comment_id, "FROG"),
            ErrorType.Forbidden,
            "User cannot like or dislike their own comment",
        )
    comment.like(session, comment_id, "READER")
    assert comment.is_liked(session, comment_id, "READER")[1] is True
    comment.remove_like(session, comment_id, "READER")
    assert comment.is_liked(session, comment_id, "reader")[1] is False

    comment.dislike(session, comment_id, "READER")
    assert comment.is_disliked(session, comment_id, "READER")[1] is True
    comment.remove_dislike(session, comment_id, "READER")
    assert comment.is_disliked(session, comment_id, "reader")[1] is False

    assert not comment.delete(session, comment_id, "FROG").is_error


def test_from_article_deep_branch_no_recursion_error(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})
    depth = 1100
    parent_id: int | None = None
    created_ids: list[int] = []

    for idx in range(depth):
        row = scheme.Comment(
            article_id=article_id,
            author_username="author",
            text=f"c{idx}",
            parent_id=parent_id,
            creation_date=1000 + idx,
        )
        session.add(row)
        session.flush()
        created_ids.append(row.id)
        parent_id = row.id

    status, tree = comment.from_article(session, article_id)

    assert not status.is_error
    assert len(tree) == 1
    current = tree[0]
    for level, expected_id in enumerate(created_ids):
        assert current["id"] == expected_id
        expected_parent = -1 if level == 0 else created_ids[level - 1]
        assert current["parent_id"] == expected_parent
        answers_list = current["answers"]
        assert isinstance(answers_list, list)
        if level == depth - 1:
            assert answers_list == []
        else:
            assert len(answers_list) == 1
            current = answers_list[0]


def test_from_article_orders_by_creation_date_then_id(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(session, "t", {}, "author", {})

    # Создаём корни в порядке id, не совпадающем с creation_date,
    # плюс два комментария с равной creation_date для проверки tie-breaker по id.
    root_late = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="root_late",
        parent_id=None,
        creation_date=3000,
    )
    root_tie_1 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="root_tie_1",
        parent_id=None,
        creation_date=2000,
    )
    root_tie_2 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="root_tie_2",
        parent_id=None,
        creation_date=2000,
    )
    root_early = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="root_early",
        parent_id=None,
        creation_date=1000,
    )
    session.add_all([root_late, root_tie_1, root_tie_2, root_early])
    session.flush()

    ans_late = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="ans_late",
        parent_id=root_early.id,
        creation_date=5000,
    )
    ans_tie_1 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="ans_tie_1",
        parent_id=root_early.id,
        creation_date=4000,
    )
    ans_tie_2 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="ans_tie_2",
        parent_id=root_early.id,
        creation_date=4000,
    )
    ans_early = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="ans_early",
        parent_id=root_early.id,
        creation_date=3000,
    )
    session.add_all([ans_late, ans_tie_1, ans_tie_2, ans_early])
    session.flush()

    status, tree = comment.from_article(session, article_id)

    assert not status.is_error
    assert [node["id"] for node in tree] == [
        root_early.id,
        root_tie_1.id,
        root_tie_2.id,
        root_late.id,
    ]
    answers_list = tree[0]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [
        ans_early.id,
        ans_tie_1.id,
        ans_tie_2.id,
        ans_late.id,
    ]


def test_from_article_empty_and_out_of_order_or_orphan_rows(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    empty_article_id = article.post(session, "empty", {}, "author", {})

    status, empty_tree = comment.from_article(session, empty_article_id)
    assert not status.is_error
    assert empty_tree == []

    # Дочерняя строка идёт раньше родительской;
    # сирота (parent_id=999) не попадает в ветку.
    rows = [
        _row(3, parent_id=2),
        _row(2, parent_id=1),
        _row(1, parent_id=None),
        _row(4, parent_id=999),
    ]
    answers_of_1 = comment.answers(1, rows)
    assert [node["id"] for node in answers_of_1] == [2]
    nested = answers_of_1[0]["answers"]
    assert isinstance(nested, list)
    assert [node["id"] for node in nested] == [3]

    root_node = comment._tree_node(rows[2], rows)
    root_answers = root_node["answers"]
    assert isinstance(root_answers, list)
    assert [node["id"] for node in root_answers] == [2]


def test_delete_already_deleted_comment_returns_not_found_for_stranger(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(session, "t", {}, "author", {})
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    assert not comment.delete(session, comment_id, "author").is_error

    assert_error_status(
        comment.delete(session, comment_id, "reader"),
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )
