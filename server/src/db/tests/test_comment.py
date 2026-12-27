"""
Этот файл служит для хранения unit-тестов src/db/comment.py: сборки дерева
комментариев (без БД) и добавления, удаления и реакций на настоящей MySQL.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from src.db import article, comment, scheme, user
from src.request_status import ErrorType, Status
from src.tests.helpers import assert_error_status


def _row(
    id: int,
    parent_id: int | None = None,
    is_deleted: bool = False,
    creation_date: int = 1000,
) -> comment._CommentRow:
    """Строит заменитель строки из comment.from_article: дереву нужны только поля.

    Args:
        id: id комментария.
        parent_id: id родительского комментария или `None` для верхнего уровня.
        is_deleted: удалён ли комментарий.
        creation_date: дата создания комментария (мс с 1970 года).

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
            creation_date=creation_date,
        ),
    )


def test_tree_node_top_level_uses_minus_one() -> None:
    authors: dict[str, dict[str, object]] = {
        "frog": {
            "username": "frog",
            "nickname": "Frog",
            "avatar": "avatar",
            "description": "desc",
            "is_deleted": False,
        }
    }
    assert comment.answers(
        None, [_row(1, creation_date=12345)], authors_by_username=authors
    )[0] == {
        "id": 1,
        "parent_id": -1,
        "is_deleted": False,
        "answers": [],
        "author_preview": authors["frog"],
        "text": "text 1",
        "creation_date": 12345,
        "likes": 0,
        "dislikes": 0,
        "rating": 0,
        "is_liked": False,
        "is_disliked": False,
    }


def test_tree_node_deleted_is_stub_with_answers() -> None:
    rows = [_row(1, is_deleted=True), _row(2, parent_id=1)]

    node = comment.answers(None, rows)[0]

    assert "text" not in node
    assert "author_preview" not in node
    assert "author_username" not in node
    answers_list = node["answers"]
    assert isinstance(answers_list, list)
    assert [answer["id"] for answer in answers_list] == [2]


def test_answers_are_nested() -> None:
    rows = [_row(1), _row(2, parent_id=1), _row(3, parent_id=2), _row(4, parent_id=1)]

    tree = comment.answers(1, rows)

    assert [node["id"] for node in tree] == [4, 2]
    assert tree[0]["answers"] == []
    answers_list = tree[1]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [3]


def test_from_article_returns_only_this_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    other_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, parent = comment.add(session, article_id, -1, "parent", "author")
    assert parent is not None
    _, answer = comment.add(session, article_id, parent, "answer", "author")
    comment.add(session, other_id, -1, "other", "author")

    _, tree = comment.from_article(session, article_id)
    assert tree is not None

    assert [node["id"] for node in tree] == [parent]
    answers_list = tree[0]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [answer]


def test_add_rejects_parent_from_other_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    other_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    assert_error_status(
        comment.delete(session, comment_id, "reader"),
        ErrorType.Forbidden,
        "Only the article author can delete comments",
    )
    assert not comment.delete(session, comment_id, "author").is_error
    assert not comment.delete(session, comment_id, "author").is_error
    status, header = comment.get_status_and_creation_date(session, comment_id)
    assert not status.is_error
    assert header is not None and header[0] is True


def test_comment_of_deleted_article_is_hidden_not_stub(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    article.delete(session, article_id, "author")

    assert comment.is_comment_not_exist(session, comment_id)
    hidden_status, hidden_header = comment.get_status_and_creation_date(
        session, comment_id
    )
    assert_error_status(
        hidden_status,
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )
    assert hidden_header is None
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    comment.dislike(session, comment_id, "reader")
    assert comment.reaction_counts(session, comment_id)[1] == (0, 1)

    comment.like(session, comment_id, "reader")
    assert comment.reaction_counts(session, comment_id)[1] == (1, 0)


def test_is_liked_of_unknown_comment_is_false(session: Session) -> None:
    assert comment.is_liked(session, 0, "reader")[1] is False
    assert comment.is_disliked(session, 0, "reader")[1] is False


def test_own_comment_reactions_are_forbidden(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    for react in (comment.like, comment.dislike):
        assert_error_status(
            react(session, comment_id, "author"),
            ErrorType.Forbidden,
            "User cannot like or dislike their own comment",
        )
    assert comment.reaction_counts(session, comment_id)[1] == (0, 0)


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
        comment.reaction_counts,
        comment.get_status_and_creation_date,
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "frog",
        {"text": "p", "image": ""},
    )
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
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
    assert tree is not None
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
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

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
    assert tree is not None
    assert [node["id"] for node in tree] == [
        root_late.id,
        root_tie_2.id,
        root_tie_1.id,
        root_early.id,
    ]
    answers_list = tree[3]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [
        ans_late.id,
        ans_tie_2.id,
        ans_tie_1.id,
        ans_early.id,
    ]


def test_from_article_empty_and_out_of_order_or_orphan_rows(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    empty_article_id = article.post(
        session,
        "empty",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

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

    root_node = comment.answers(None, rows)[0]
    root_answers = root_node["answers"]
    assert isinstance(root_answers, list)
    assert [node["id"] for node in root_answers] == [2]


def test_delete_already_deleted_comment_returns_not_found_for_stranger(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "author")
    assert comment_id is not None

    assert not comment.delete(session, comment_id, "author").is_error

    assert_error_status(
        comment.delete(session, comment_id, "reader"),
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )


def test_delete_allows_only_article_author(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("article_author")
    add_user("commenter")
    add_user("stranger")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "article_author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "reader comment", "commenter")
    assert comment_id is not None

    # Посторонний не может удалить чужой комментарий.
    assert_error_status(
        comment.delete(session, comment_id, "stranger"),
        ErrorType.Forbidden,
        "Only the article author can delete comments",
    )
    # Автор комментария тоже не может удалить собственный комментарий под чужой статьёй.
    assert_error_status(
        comment.delete(session, comment_id, "commenter"),
        ErrorType.Forbidden,
        "Only the article author can delete comments",
    )
    before_status, before_header = comment.get_status_and_creation_date(
        session, comment_id
    )
    assert not before_status.is_error
    assert before_header is not None and before_header[0] is False

    # Автор статьи может удалить чужой комментарий (включая регистронезависимо)
    # и повторно вызвать удаление идемпотентно.
    assert not comment.delete(session, comment_id, "ARTICLE_AUTHOR").is_error
    after_status, after_header = comment.get_status_and_creation_date(
        session, comment_id
    )
    assert not after_status.is_error
    assert after_header is not None and after_header[0] is True
    assert not comment.delete(session, comment_id, "article_author").is_error

    # После удаления автор комментария получает NotFound (как любой не-автор статьи).
    assert_error_status(
        comment.delete(session, comment_id, "commenter"),
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )


@contextmanager
def _capture_sql(session: Session) -> Generator[list[str], None, None]:
    """Перехватывает тексты SQL-запросов, выполняемых в текущей сессии."""
    statements: list[str] = []

    def on_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        statements.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", on_execute)
    try:
        yield statements
    finally:
        event.remove(bind, "before_cursor_execute", on_execute)


def test_from_article_returns_not_found_for_deleted_or_unknown_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "visible", "author")
    assert comment_id is not None

    # Несуществующая статья -> NotFound.
    status_missing, tree_missing = comment.from_article(session, article_id + 100)
    assert_error_status(
        status_missing,
        ErrorType.NotFound,
        f"Cannot find article with id: {article_id + 100}",
    )
    assert tree_missing is None

    # Мягко удалённая статья -> NotFound, даже если у неё были комментарии.
    assert not article.delete(session, article_id, "author").is_error
    status_deleted, tree_deleted = comment.from_article(session, article_id)
    assert_error_status(
        status_deleted,
        ErrorType.NotFound,
        f"Cannot find article with id: {article_id}",
    )
    assert tree_deleted is None


def test_from_article_enriches_active_comments_and_keeps_deleted_as_stub(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("viewer")
    add_user("other")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    _, root_id = comment.add(session, article_id, -1, "root text", "author")
    assert root_id is not None
    _, reply_id = comment.add(session, article_id, root_id, "reply text", "other")
    assert reply_id is not None
    _, deleted_id = comment.add(session, article_id, root_id, "will delete", "author")
    assert deleted_id is not None

    # Ставим реакции на активные комментарии и на комментарий, который затем удалим.
    assert not comment.like(session, root_id, "viewer").is_error
    assert not comment.like(session, root_id, "other").is_error
    assert not comment.dislike(session, reply_id, "viewer").is_error
    assert not comment.like(session, deleted_id, "viewer").is_error
    assert not comment.delete(session, deleted_id, "author").is_error

    root_status, root_header = comment.get_status_and_creation_date(session, root_id)
    assert not root_status.is_error and root_header is not None
    assert root_header[0] is False
    root_date = root_header[1]

    reply_status, reply_header = comment.get_status_and_creation_date(session, reply_id)
    assert not reply_status.is_error and reply_header is not None
    assert reply_header[0] is False
    reply_date = reply_header[1]

    # Авторизованный пользователь (проверяем также регистронезависимость username).
    status, tree = comment.from_article(session, article_id, "VIEWER")
    assert not status.is_error
    assert tree is not None
    assert len(tree) == 1

    root_node = tree[0]
    assert root_node["id"] == root_id
    assert root_node["creation_date"] == root_date
    assert root_node["likes"] == 2
    assert root_node["dislikes"] == 0
    assert root_node["rating"] == 2
    assert root_node["is_liked"] is True
    assert root_node["is_disliked"] is False

    answers_list = root_node["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [deleted_id, reply_id]

    deleted_node = answers_list[0]
    assert deleted_node == {
        "id": deleted_id,
        "parent_id": root_id,
        "is_deleted": True,
        "answers": [],
    }

    reply_node = answers_list[1]
    assert reply_node["creation_date"] == reply_date
    assert reply_node["likes"] == 0
    assert reply_node["dislikes"] == 1
    assert reply_node["rating"] == -1
    assert reply_node["is_liked"] is False
    assert reply_node["is_disliked"] is True

    # Гость (username=None): счётчики и creation_date есть, флаги реакций False.
    status_guest, guest_tree = comment.from_article(session, article_id, None)
    assert not status_guest.is_error
    assert guest_tree is not None
    guest_root = guest_tree[0]
    assert guest_root["likes"] == 2
    assert guest_root["dislikes"] == 0
    assert guest_root["rating"] == 2
    assert guest_root["is_liked"] is False
    assert guest_root["is_disliked"] is False
    guest_answers = guest_root["answers"]
    assert isinstance(guest_answers, list)
    assert guest_answers[1]["is_liked"] is False
    assert guest_answers[1]["is_disliked"] is False


def test_from_article_uses_constant_query_count(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("viewer")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    # Для статьи без активных комментариев таблицы реакций вообще не опрашиваются.
    _, only_deleted_id = comment.add(session, article_id, -1, "deleted", "author")
    assert only_deleted_id is not None
    assert not comment.delete(session, only_deleted_id, "author").is_error

    with _capture_sql(session) as sql_no_active:
        status_empty, tree_empty = comment.from_article(session, article_id, "viewer")
    assert not status_empty.is_error
    assert tree_empty is not None
    assert all("comment_reactions" not in stmt for stmt in sql_no_active)

    # 1 активный комментарий с реакцией.
    _, c1 = comment.add(session, article_id, -1, "c1", "author")
    assert c1 is not None
    assert not comment.like(session, c1, "viewer").is_error

    with _capture_sql(session) as sql_one:
        status_one, _ = comment.from_article(session, article_id, "viewer")
    assert not status_one.is_error

    # Добавляем ещё 5 активных комментариев от РАЗНЫХ авторов с реакциями:
    # число SQL-запросов не растёт (нет N+1 ни по реакциям, ни по users).
    for idx in range(5):
        commenter = f"commenter_{idx}"
        add_user(commenter)
        _, cid = comment.add(session, article_id, c1, f"reply {idx}", commenter)
        assert cid is not None
        if idx % 2 == 0:
            assert not comment.like(session, cid, "viewer").is_error
        else:
            assert not comment.dislike(session, cid, "viewer").is_error

    with _capture_sql(session) as sql_six:
        status_six, _ = comment.from_article(session, article_id, "viewer")
    assert not status_six.is_error
    assert len(sql_six) == len(sql_one)


def test_from_article_author_preview_active_and_deleted_author(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("active_commenter")
    add_user("deleted_commenter")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    _, active_cid = comment.add(
        session, article_id, -1, "from active", "active_commenter"
    )
    assert active_cid is not None
    _, deleted_author_cid = comment.add(
        session, article_id, -1, "from deleted", "deleted_commenter"
    )
    assert deleted_author_cid is not None
    assert not user.delete(session, "deleted_commenter").is_error

    status, tree = comment.from_article(session, article_id)
    assert not status.is_error
    assert tree is not None
    assert [node["id"] for node in tree] == [deleted_author_cid, active_cid]

    deleted_author_node, active_node = tree
    assert "author_username" not in active_node
    assert active_node["author_preview"] == {
        "username": "active_commenter",
        "nickname": "active_commenter_nickname",
        "avatar": None,
        "description": None,
        "is_deleted": False,
    }
    assert "author_username" not in deleted_author_node
    assert deleted_author_node["author_preview"] == {"is_deleted": True}
    assert deleted_author_node["text"] == "from deleted"


def test_get_status_and_creation_date_covers_all_states(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("commenter")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    _, root_id = comment.add(session, article_id, -1, "root", "author")
    assert root_id is not None
    _, reply_id = comment.add(session, article_id, root_id, "reply", "commenter")
    assert reply_id is not None

    root_row = session.get(scheme.Comment, root_id)
    reply_row = session.get(scheme.Comment, reply_id)
    assert root_row is not None and reply_row is not None

    # Активный корневой комментарий и ответ: OK, is_deleted=False, точная дата.
    root_status, root_header = comment.get_status_and_creation_date(session, root_id)
    assert not root_status.is_error
    assert root_header == (False, root_row.creation_date)

    reply_status, reply_header = comment.get_status_and_creation_date(session, reply_id)
    assert not reply_status.is_error
    assert reply_header == (False, reply_row.creation_date)

    # Мягко удалённый комментарий при живой статье: OK, is_deleted=True, дата сохранена.
    assert not comment.delete(session, reply_id, "author").is_error
    deleted_status, deleted_header = comment.get_status_and_creation_date(
        session, reply_id
    )
    assert not deleted_status.is_error
    assert deleted_header == (True, reply_row.creation_date)

    # Отсутствующий комментарий -> NotFound.
    missing_status, missing_header = comment.get_status_and_creation_date(session, 0)
    assert_error_status(
        missing_status, ErrorType.NotFound, "Cannot find comment with id: 0"
    )
    assert missing_header is None

    # После удаления статьи и активный, и мягко удалённый комментарии скрыты (NotFound).
    assert not article.delete(session, article_id, "author").is_error
    for hidden_id in (root_id, reply_id):
        hidden_status, hidden_header = comment.get_status_and_creation_date(
            session, hidden_id
        )
        assert_error_status(
            hidden_status,
            ErrorType.NotFound,
            f"Cannot find comment with id: {hidden_id}",
        )
        assert hidden_header is None


def test_answers_sorts_by_rating_desc_and_tie_breaker_desc_default() -> None:
    """REQ-CMT-004 (AC-01, AC-02): по умолчанию дерево сортируется на каждом
    уровне по (rating DESC, creation_date DESC, id DESC), а мягко удалённая
    заглушка получает эффективный рейтинг 0 без раскрытия прежних реакций.
    """
    rows = [
        _row(1, parent_id=None, creation_date=500),  # D: rating -1
        _row(2, parent_id=None, creation_date=1000),  # A: rating +2 (ранний)
        _row(3, parent_id=None, creation_date=2000),  # B: rating +2 (поздний)
        _row(4, parent_id=None, creation_date=3000),  # C: rating 0
        # Вложенный уровень под корнем 3: P(+1), X(deleted, +3 в БД), Z(0), N(-1).
        _row(10, parent_id=3, creation_date=500),  # N: rating -1
        _row(11, parent_id=3, is_deleted=True, creation_date=1000),  # X: deleted
        _row(12, parent_id=3, creation_date=1500),  # Z: rating 0
        _row(13, parent_id=3, creation_date=2000),  # P: rating +1
        # Третий уровень под удалённой заглушкой 11.
        _row(20, parent_id=11, creation_date=2100),  # X1: rating -1
        _row(21, parent_id=11, creation_date=2200),  # X2: rating +2
    ]
    likes = {2: 2, 3: 3, 11: 3, 13: 1, 21: 2}
    dislikes = {1: 1, 3: 1, 10: 1, 20: 1}

    tree = comment.answers(None, rows, likes_by_id=likes, dislikes_by_id=dislikes)

    assert [node["id"] for node in tree] == [3, 2, 4, 1]
    nested = tree[0]["answers"]
    assert isinstance(nested, list)
    assert [node["id"] for node in nested] == [13, 12, 11, 10]
    deleted_node = nested[2]
    assert deleted_node["is_deleted"] is True
    assert "rating" not in deleted_node
    deleted_answers = deleted_node["answers"]
    assert isinstance(deleted_answers, list)
    assert [node["id"] for node in deleted_answers] == [21, 20]

    # Проверка tie-breaker по id DESC при равных rating и creation_date.
    tie_rows = [
        _row(100, parent_id=None, creation_date=5000),
        _row(101, parent_id=None, creation_date=5000),
    ]
    tie_tree = comment.answers(None, tie_rows, likes_by_id={100: 1, 101: 1})
    assert [node["id"] for node in tie_tree] == [101, 100]

    # Проверка, что неподдерживаемый sort_mode отклоняется явно (без фолбэка).
    with pytest.raises(ValueError, match="Unsupported comment sort mode"):
        comment.answers(None, rows, sort_mode=cast(comment.CommentSort, "oldest"))


def test_answers_sorts_by_newest_desc_on_every_level() -> None:
    """REQ-CMT-004 (AC-01, AC-02): в режиме newest на каждом уровне дерева
    (корни, ответы, дети удалённой заглушки) действует единый порядок
    (creation_date DESC, id DESC); свежий ответ не поднимает старый корень.
    """
    rows = [
        _row(1, parent_id=None, creation_date=500),  # D (старый корень)
        _row(2, parent_id=None, creation_date=1000),  # A
        _row(3, parent_id=None, creation_date=2000),  # B
        _row(4, parent_id=None, creation_date=3000),  # C (самый свежий корень)
        _row(5, parent_id=1, creation_date=9000),  # очень свежий ответ в ветке D
        _row(10, parent_id=3, creation_date=500),
        _row(11, parent_id=3, is_deleted=True, creation_date=1000),
        _row(12, parent_id=3, creation_date=1500),
        _row(13, parent_id=3, creation_date=2000),
        _row(20, parent_id=11, creation_date=2100),
        _row(21, parent_id=11, creation_date=2100),  # tie-breaker по id DESC
    ]
    # Высокий рейтинг у старых узлов не влияет на порядок в режиме newest.
    likes = {1: 50, 10: 20, 20: 10}

    tree = comment.answers(None, rows, likes_by_id=likes, sort_mode="newest")

    assert [node["id"] for node in tree] == [4, 3, 2, 1]
    nested_b = tree[1]["answers"]
    assert isinstance(nested_b, list)
    assert [node["id"] for node in nested_b] == [13, 12, 11, 10]
    deleted_answers = nested_b[2]["answers"]
    assert isinstance(deleted_answers, list)
    assert [node["id"] for node in deleted_answers] == [21, 20]


def test_from_article_sorts_by_rating_and_newest_with_deleted_stubs(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """REQ-CMT-004 (AC-01, AC-02, AC-05): интеграционная проверка сортировки
    rating и newest на MySQL для корней, вложенных уровней, отрицательного
    рейтинга, ничьих и мягко удалённой заглушки со старыми реакциями.
    """
    add_user("author")
    add_user("u1")
    add_user("u2")
    add_user("u3")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    root_d = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="D",
        parent_id=None,
        creation_date=500,
    )
    root_a = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="A",
        parent_id=None,
        creation_date=1000,
    )
    root_b = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="B",
        parent_id=None,
        creation_date=2000,
    )
    root_c = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="C",
        parent_id=None,
        creation_date=3000,
    )
    session.add_all([root_d, root_a, root_b, root_c])
    session.flush()

    # Свежий ответ внутри старой ветки D не должен поднимать D в newest.
    fresh_in_d = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="fresh_in_D",
        parent_id=root_d.id,
        creation_date=9000,
    )
    # Вложенный уровень под B: P(+1), X(deleted, до удаления +3), Z(0), N(-1).
    ans_n = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="N",
        parent_id=root_b.id,
        creation_date=500,
    )
    ans_x = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="X",
        parent_id=root_b.id,
        creation_date=1000,
    )
    ans_z = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="Z",
        parent_id=root_b.id,
        creation_date=1500,
    )
    ans_p = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="P",
        parent_id=root_b.id,
        creation_date=2000,
    )
    session.add_all([fresh_in_d, ans_n, ans_x, ans_z, ans_p])
    session.flush()

    ans_x1 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="X1",
        parent_id=ans_x.id,
        creation_date=2200,
    )
    ans_x2 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="X2",
        parent_id=ans_x.id,
        creation_date=2100,
    )
    session.add_all([ans_x1, ans_x2])
    session.flush()

    # Реакции: A(+2), B(+2), C(0), D(-1), P(+1), X(+3 до удаления), Z(0), N(-1),
    # X1(-1, более новый), X2(+2, более старый).
    for voter in ("u1", "u2"):
        assert not comment.like(session, root_a.id, voter).is_error
        assert not comment.like(session, root_b.id, voter).is_error
        assert not comment.like(session, ans_x2.id, voter).is_error
    assert not comment.dislike(session, root_d.id, "u1").is_error
    assert not comment.like(session, ans_p.id, "u1").is_error
    for voter in ("u1", "u2", "u3"):
        assert not comment.like(session, ans_x.id, voter).is_error
    assert not comment.dislike(session, ans_n.id, "u1").is_error
    assert not comment.dislike(session, ans_x1.id, "u1").is_error
    assert not comment.delete(session, ans_x.id, "author").is_error

    # Проверка режима rating (по умолчанию и явно).
    for rating_tree in (
        comment.from_article(session, article_id, "u1")[1],
        comment.from_article(session, article_id, "u1", comments_sort="rating")[1],
    ):
        assert rating_tree is not None
        assert [node["id"] for node in rating_tree] == [
            root_b.id,
            root_a.id,
            root_c.id,
            root_d.id,
        ]
        b_answers = rating_tree[0]["answers"]
        assert isinstance(b_answers, list)
        assert [node["id"] for node in b_answers] == [
            ans_p.id,
            ans_z.id,
            ans_x.id,
            ans_n.id,
        ]
        x_node = b_answers[2]
        assert set(x_node.keys()) == {"id", "parent_id", "is_deleted", "answers"}
        assert x_node["is_deleted"] is True
        x_answers = x_node["answers"]
        assert isinstance(x_answers, list)
        assert [node["id"] for node in x_answers] == [ans_x2.id, ans_x1.id]

    # Проверка режима newest (единый порядок creation_date DESC, id DESC на всех
    # уровнях).
    status_newest, newest_tree = comment.from_article(
        session, article_id, "u1", comments_sort="newest"
    )
    assert not status_newest.is_error and newest_tree is not None
    assert [node["id"] for node in newest_tree] == [
        root_c.id,
        root_b.id,
        root_a.id,
        root_d.id,
    ]
    b_newest = newest_tree[1]["answers"]
    assert isinstance(b_newest, list)
    assert [node["id"] for node in b_newest] == [
        ans_p.id,
        ans_z.id,
        ans_x.id,
        ans_n.id,
    ]
    x_newest = b_newest[2]["answers"]
    assert isinstance(x_newest, list)
    assert [node["id"] for node in x_newest] == [ans_x1.id, ans_x2.id]

    # Проверка fail-loud при невалидном comments_sort до обращений к БД.
    with (
        _capture_sql(session) as sql_invalid,
        pytest.raises(ValueError, match="Unsupported comment sort mode"),
    ):
        comment.from_article(
            session,
            article_id,
            comments_sort=cast(comment.CommentSort, "invalid"),
        )
    assert sql_invalid == []


def test_from_article_stubs_only_sorts_without_author_or_reaction_queries(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """REQ-CMT-004 (AC-02, AC-04): статья только с мягко удалёнными заглушками
    сортируется по (creation_date DESC, id DESC) на всех уровнях в обоих
    режимах без обращений к таблицам users и comment_reactions.
    """
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    d1 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="D1",
        parent_id=None,
        creation_date=1000,
        is_deleted=True,
    )
    d2 = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="D2",
        parent_id=None,
        creation_date=2000,
        is_deleted=True,
    )
    session.add_all([d1, d2])
    session.flush()
    d2_a = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="D2_a",
        parent_id=d2.id,
        creation_date=2100,
        is_deleted=True,
    )
    d2_b = scheme.Comment(
        article_id=article_id,
        author_username="author",
        text="D2_b",
        parent_id=d2.id,
        creation_date=2200,
        is_deleted=True,
    )
    session.add_all([d2_a, d2_b])
    session.flush()

    for mode in ("newest", "rating"):
        sort_mode: comment.CommentSort = "newest" if mode == "newest" else "rating"
        with _capture_sql(session) as sql_stmts:
            status, tree = comment.from_article(
                session, article_id, "author", comments_sort=sort_mode
            )
        assert not status.is_error and tree is not None
        assert [node["id"] for node in tree] == [d2.id, d1.id]
        d2_answers = tree[0]["answers"]
        assert isinstance(d2_answers, list)
        assert [node["id"] for node in d2_answers] == [d2_b.id, d2_a.id]
        assert all("users" not in stmt for stmt in sql_stmts)
        assert all("comment_reactions" not in stmt for stmt in sql_stmts)


def test_from_article_deep_branch_newest_no_recursion_error(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """REQ-CMT-004 (AC-04): глубокая ветка (1100 уровней) в режиме newest
    собирается и сортируется итеративно без RecursionError.
    """
    add_user("author")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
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

    status, tree = comment.from_article(session, article_id, comments_sort="newest")
    assert not status.is_error and tree is not None
    assert len(tree) == 1
    current = tree[0]
    for level, expected_id in enumerate(created_ids):
        assert current["id"] == expected_id
        answers_list = current["answers"]
        assert isinstance(answers_list, list)
        if level == depth - 1:
            assert answers_list == []
        else:
            assert len(answers_list) == 1
            current = answers_list[0]
