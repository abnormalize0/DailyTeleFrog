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

    assert [node["id"] for node in tree] == [2, 4]
    answers_list = tree[0]["answers"]
    assert isinstance(answers_list, list)
    assert [node["id"] for node in answers_list] == [3]
    assert tree[1]["answers"] == []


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
    assert [node["id"] for node in answers_list] == [reply_id, deleted_id]

    reply_node = answers_list[0]
    assert reply_node["creation_date"] == reply_date
    assert reply_node["likes"] == 0
    assert reply_node["dislikes"] == 1
    assert reply_node["rating"] == -1
    assert reply_node["is_liked"] is False
    assert reply_node["is_disliked"] is True

    deleted_node = answers_list[1]
    assert deleted_node == {
        "id": deleted_id,
        "parent_id": root_id,
        "is_deleted": True,
        "answers": [],
    }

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
    assert guest_answers[0]["is_liked"] is False
    assert guest_answers[0]["is_disliked"] is False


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
    assert [node["id"] for node in tree] == [active_cid, deleted_author_cid]

    active_node, deleted_author_node = tree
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
