"""
Компактные unit-тесты `src/db/article.py` на реальной MySQL: публикация, теги
(включая дубликаты и non-1062 `IntegrityError`), реакции, удаление, граничные
ветки для несуществующих/удалённых статей и защита от битого `article_preview`.
"""

from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.db import article
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status


def test_article_post_tags_reactions_delete_and_missing_branches(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")

    aid = article.post(
        session,
        "Title",
        [{"type": "text", "content": "Body"}],
        "author",
        {"text": "Preview", "image": ""},
    )
    assert not article.add_tags(session, ["RPG", "Indie"], aid).is_error
    assert sorted(article.tags(session, aid)[1] or []) == ["Indie", "RPG"]

    # Дубликат тегов без учёта регистра -> InvalidParameters; FK-ошибка пробрасывается.
    assert_error_status(
        article.add_tags(session, ["rpg"], aid),
        ErrorType.InvalidParameters,
        "Article tags must be unique",
    )
    session.rollback()
    with pytest.raises(IntegrityError):
        article.add_tags(session, ["orphan"], 999999)
    session.rollback()

    # Пересоздаём статью после rollback.
    add_user("author")
    add_user("reader")
    aid = article.post(
        session,
        "Title",
        [{"type": "text", "content": "Body"}],
        "author",
        {"text": "Preview", "image": ""},
    )

    # Реакции: запрет на свою статью, переключение, снятие, гость и missing.
    own_msg = "User cannot like or dislike their own article"
    assert_error_status(
        article.like(session, aid, "author"), ErrorType.Forbidden, own_msg
    )
    assert_error_status(
        article.dislike(session, aid, "author"), ErrorType.Forbidden, own_msg
    )
    assert not article.like(session, aid, "reader").is_error
    assert article.is_liked(session, aid, "reader")[1] is True
    assert article.is_disliked(session, aid, "reader")[1] is False
    assert article.is_liked(session, aid, None)[1] is False
    assert article.is_disliked(session, aid, None)[1] is False
    assert not article.dislike(session, aid, "reader").is_error
    assert article.reaction_counts(session, aid)[1] == (0, 1)
    assert not article.remove_like(session, aid, "reader").is_error
    assert article.dislikes_count(session, aid)[1] == 1
    assert not article.remove_dislike(session, aid, "reader").is_error
    assert article.reaction_counts(session, aid)[1] == (0, 0)

    # Несуществующая статья: NotFound и False для флагов.
    assert article.is_liked(session, 9999, "reader")[1] is False
    assert article.is_disliked(session, 9999, "reader")[1] is False
    assert article.user_reaction(session, 9999, "reader")[1] == (False, False)
    missing_msg = "Cannot find article with id: 9999"
    for st in (
        article.get(session, 9999)[0],
        article.creation_date(session, 9999)[0],
        article.likes_count(session, 9999)[0],
        article.dislikes_count(session, 9999)[0],
        article.reaction_counts(session, 9999)[0],
        article.comments_count(session, 9999)[0],
        article.tags(session, 9999)[0],
        article.like(session, 9999, "reader"),
        article.dislike(session, 9999, "reader"),
        article.remove_like(session, 9999, "reader"),
        article.remove_dislike(session, 9999, "reader"),
        article.delete(session, 9999, "author"),
    ):
        assert_error_status(st, ErrorType.NotFound, missing_msg)

    # Удаление: чужому 403, автору 204 идемпотентно, после удаления чужому 404.
    assert_error_status(
        article.delete(session, aid, "reader"),
        ErrorType.Forbidden,
        "User cannot delete someone else's article",
    )
    assert not article.delete(session, aid, "author").is_error
    assert not article.delete(session, aid, "author").is_error
    assert_error_status(
        article.delete(session, aid, "reader"),
        ErrorType.NotFound,
        f"Cannot find article with id: {aid}",
    )


def test_get_previews_rejects_corrupted_non_dict_preview_in_db(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    aid = article.post(
        session,
        "Title",
        [{"type": "text", "content": "Body"}],
        "author",
        {"text": "Preview", "image": ""},
    )
    session.execute(
        text("UPDATE articles SET article_preview = '[]' WHERE id = :aid"),
        {"aid": aid},
    )
    session.flush()
    with pytest.raises(TypeError, match="JSON object"):
        article.previews_by_ids(session, [aid], None)
