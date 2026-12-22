"""
Этот файл служит для хранения unit-тестов src/db/comment.py::get на настоящей MySQL.
"""

from collections.abc import Callable

from sqlalchemy.orm import Session

from src.db import article, comment, user
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status


def test_comment_get_active_root_reply_and_reactions(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Активный комментарий возвращает плоский ресурс с author_preview и реакциями."""
    add_user("author")
    add_user("commenter")
    add_user("viewer")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    status, root_id = comment.add(session, article_id, -1, "Root text", "commenter")
    assert not status.is_error and root_id is not None
    status, reply_id = comment.add(session, article_id, root_id, "Reply text", "author")
    assert not status.is_error and reply_id is not None

    assert not comment.like(session, root_id, "viewer").is_error
    assert not comment.dislike(session, root_id, "author").is_error

    # Проверка для авторизованного пользователя, поставившего лайк.
    status, data = comment.get(session, root_id, "viewer")
    assert not status.is_error and data is not None
    assert data["id"] == root_id
    assert data["article_id"] == article_id
    assert data["parent_id"] == -1
    assert data["is_deleted"] is False
    assert data["text"] == "Root text"
    assert isinstance(data["creation_date"], int)
    assert data["likes"] == 1
    assert data["dislikes"] == 1
    assert data["rating"] == 0
    assert data["is_liked"] is True
    assert data["is_disliked"] is False
    assert "answers" not in data
    assert data["author_preview"] == {
        "avatar": None,
        "nickname": "commenter_nickname",
        "description": None,
        "username": "commenter",
        "is_deleted": False,
    }

    # Проверка для пользователя, поставившего дизлайк (в разном регистре username).
    status, author_view = comment.get(session, root_id, "AUTHOR")
    assert not status.is_error and author_view is not None
    assert author_view["is_liked"] is False
    assert author_view["is_disliked"] is True

    # Проверка для гостя (username=None): is_liked/is_disliked всегда False.
    status, guest_view = comment.get(session, reply_id, None)
    assert not status.is_error and guest_view is not None
    assert guest_view["id"] == reply_id
    assert guest_view["article_id"] == article_id
    assert guest_view["parent_id"] == root_id
    assert guest_view["is_liked"] is False
    assert guest_view["is_disliked"] is False


def test_comment_get_deleted_author_deleted_comment_and_deleted_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Проверяет удалённого автора, мягко удалённый комментарий и удалённую статью."""
    add_user("author")
    add_user("commenter")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    status, root_id = comment.add(session, article_id, -1, "Root text", "commenter")
    assert not status.is_error and root_id is not None
    status, reply_id = comment.add(session, article_id, root_id, "Reply text", "author")
    assert not status.is_error and reply_id is not None

    # Проверка, что несуществующий комментарий даёт NotFound.
    status, missing = comment.get(session, reply_id + 100, None)
    assert_error_status(
        status,
        ErrorType.NotFound,
        f"Cannot find comment with id: {reply_id + 100}",
    )
    assert missing is None

    # Проверка, что после удаления аккаунта автора author_preview обезличивается,
    # но сам комментарий остаётся доступен.
    assert not user.delete(session, "commenter").is_error
    status, data = comment.get(session, root_id, None)
    assert not status.is_error and data is not None
    assert data["is_deleted"] is False
    assert data["text"] == "Root text"
    assert data["author_preview"] == {"is_deleted": True}

    # Проверка, что мягко удалённый комментарий отдаётся структурной заглушкой
    # без автора, текста и реакций.
    assert not comment.delete(session, reply_id, "author").is_error
    status, stub = comment.get(session, reply_id, "author")
    assert not status.is_error and stub is not None
    assert stub == {
        "id": reply_id,
        "article_id": article_id,
        "parent_id": root_id,
        "is_deleted": True,
    }

    # Проверка, что после удаления статьи NotFound возвращается и для активного,
    # и для уже удалённого комментария.
    assert not article.delete(session, article_id, "author").is_error
    for cid in (root_id, reply_id):
        status, hidden = comment.get(session, cid, None)
        assert_error_status(
            status,
            ErrorType.NotFound,
            f"Cannot find comment with id: {cid}",
        )
        assert hidden is None
