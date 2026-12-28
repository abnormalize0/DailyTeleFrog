"""
Компактные unit-тесты `app/db/comment.py` на реальной MySQL: добавление, мягкое
удаление, реакции, итеративная сборка и сортировка глубокого дерева комментариев
без `RecursionError` (`rating` и `newest`), обезличивание удалённого автора и
граничные ветки для несуществующих/удалённых комментариев.
"""

from collections.abc import Callable
from typing import cast

import pytest
from sqlalchemy.orm import Session

from app.db import article, comment, user
from app.request_status import ErrorType
from app.tests.helpers import assert_error_status


def test_comment_crud_reactions_deleted_author_and_errors(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("commenter")
    add_user("reader")
    aid = article.post(
        session,
        "Title",
        [{"type": "text", "content": "Body"}],
        "author",
        {"text": "p", "image": ""},
    )

    st, root_id = comment.add(session, aid, -1, "root", "commenter")
    assert not st.is_error and root_id is not None
    st2, child_id = comment.add(session, aid, root_id, "child", "reader")
    assert not st2.is_error and child_id is not None

    # Несуществующий/чужой родитель и невалидный comments_sort.
    assert_error_status(
        comment.add(session, aid, 99999, "bad", "reader")[0],
        ErrorType.InvalidParameters,
        "Cannot find comment with id: 99999",
    )
    with pytest.raises(ValueError, match="Unsupported comment sort"):
        comment.from_article(
            session, aid, comments_sort=cast(comment.CommentSort, "oldest")
        )

    # Реакции и запрет лайкать свой комментарий.
    assert_error_status(
        comment.like(session, root_id, "commenter"),
        ErrorType.Forbidden,
        "User cannot like or dislike their own comment",
    )
    assert not comment.like(session, root_id, "reader").is_error
    assert comment.likes_count(session, root_id)[1] == 1
    assert comment.dislikes_count(session, root_id)[1] == 0
    assert comment.is_liked(session, root_id, "reader")[1] is True
    assert comment.is_disliked(session, root_id, "reader")[1] is False
    assert comment.is_liked(session, root_id, None)[1] is False
    assert comment.is_disliked(session, root_id, None)[1] is False
    assert not comment.dislike(session, root_id, "reader").is_error
    assert comment.reaction_counts(session, root_id)[1] == (0, 1)
    assert not comment.remove_like(session, root_id, "reader").is_error
    assert not comment.remove_dislike(session, root_id, "reader").is_error

    # Обезличивание удалённого автора в дереве from_article и comment.get.
    assert not user.delete(session, "commenter").is_error
    st_tree, tree = comment.from_article(session, aid, "reader")
    assert not st_tree.is_error and tree is not None and len(tree) == 1
    assert tree[0]["author_preview"] == {"is_deleted": True}
    st_get, got = comment.get(session, root_id, "reader")
    assert not st_get.is_error and got is not None
    assert got["author_preview"] == {"is_deleted": True} and "answers" not in got

    # Удалить комментарий может только автор статьи; заглушка сохраняет ветку.
    assert_error_status(
        comment.delete(session, root_id, "reader"),
        ErrorType.Forbidden,
        "Only the article author can delete comments",
    )
    assert not comment.delete(session, root_id, "author").is_error
    assert not comment.delete(session, root_id, "author").is_error
    st_stub, stub = comment.get(session, root_id, "reader")
    assert not st_stub.is_error and stub == {
        "id": root_id,
        "article_id": aid,
        "parent_id": -1,
        "is_deleted": True,
    }

    # NotFound ветки для отсутствующих/удалённых сущностей.
    assert comment.is_liked(session, 99999, "reader")[1] is False
    assert comment.is_disliked(session, 99999, "reader")[1] is False
    assert comment.user_reaction(session, 99999, "reader")[1] == (False, False)
    assert_error_status(
        comment.from_article(session, 99999)[0],
        ErrorType.NotFound,
        "Cannot find article with id: 99999",
    )
    missing_cmt = "Cannot find comment with id: 99999"
    for st_err in (
        comment.get(session, 99999, None)[0],
        comment.likes_count(session, 99999)[0],
        comment.dislikes_count(session, 99999)[0],
        comment.reaction_counts(session, 99999)[0],
        comment.like(session, 99999, "reader"),
        comment.dislike(session, 99999, "reader"),
        comment.remove_like(session, 99999, "reader"),
        comment.remove_dislike(session, 99999, "reader"),
        comment.delete(session, 99999, "author"),
    ):
        assert_error_status(st_err, ErrorType.NotFound, missing_cmt)


@pytest.mark.parametrize("sort_mode", ["rating", "newest"])
def test_from_article_deep_branch_no_recursion_error(
    session: Session,
    add_user: Callable[[str], str],
    sort_mode: comment.CommentSort,
) -> None:
    add_user("author")
    aid = article.post(
        session,
        "Deep",
        [{"type": "text", "content": "Body"}],
        "author",
        {"text": "p", "image": ""},
    )
    depth = 1200
    parent_id = -1
    for i in range(depth):
        st, cid = comment.add(session, aid, parent_id, f"lvl-{i}", "author")
        assert not st.is_error and cid is not None
        parent_id = cid

    st, tree = comment.from_article(session, aid, "author", comments_sort=sort_mode)
    assert not st.is_error and tree is not None and len(tree) == 1
    levels = 0
    node = tree[0]
    while True:
        levels += 1
        answers = node["answers"]
        assert isinstance(answers, list)
        if not answers:
            break
        node = answers[0]
    assert levels == depth
