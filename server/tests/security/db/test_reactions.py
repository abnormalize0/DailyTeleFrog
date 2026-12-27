"""
Unit-тесты единых таблиц реакций (`article_reactions`, `comment_reactions`):
взаимоисключение лайка и дизлайка при конкурентных запросах под READ COMMITTED,
атомарность переключения, снятие строго своего типа реакции, единый снимок в
`comment.from_article` и CHECK-ограничение в MySQL.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.conftest import CommitRows
from src.db import article, comment
from src.tests.helpers import user_row


def test_concurrent_article_like_and_dislike_mutually_exclusive(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    """Параллельные `article.like` и `article.dislike` одного пользователя под
    READ COMMITTED никогда не оставляют одновременно лайк и дизлайк.
    """
    commit_rows(user_row("author"), user_row("reader"))
    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Title",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")

    for _ in range(15):
        barrier = threading.Barrier(2, timeout=5)

        def _after_select(
            _conn: object,
            _cursor: object,
            statement: str,
            *_rest: object,
            sync_barrier: threading.Barrier = barrier,
        ) -> None:
            if "FROM articles" in statement:
                sync_barrier.wait()

        event.listen(rc_engine, "after_cursor_execute", _after_select)
        try:

            def _worker(kind: str) -> None:
                with Session(rc_engine) as worker_session:
                    status = (
                        article.like(worker_session, article_id, "reader")
                        if kind == "like"
                        else article.dislike(worker_session, article_id, "reader")
                    )
                    assert not status.is_error
                    worker_session.commit()

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(_worker, "like"),
                    pool.submit(_worker, "dislike"),
                ]
                for future in futures:
                    future.result()
        finally:
            event.remove(rc_engine, "after_cursor_execute", _after_select)

        with Session(rc_engine) as check_session:
            _, is_liked = article.is_liked(check_session, article_id, "reader")
            _, is_disliked = article.is_disliked(check_session, article_id, "reader")
            _, counts = article.reaction_counts(check_session, article_id)
            assert counts is not None
            likes, dislikes = counts
            assert not (is_liked and is_disliked)
            assert likes + dislikes == 1
            assert not article.remove_like(check_session, article_id, "reader").is_error
            assert not article.remove_dislike(
                check_session, article_id, "reader"
            ).is_error
            check_session.commit()


def test_concurrent_comment_like_and_dislike_mutually_exclusive(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    """Параллельные `comment.like` и `comment.dislike` одного пользователя под
    READ COMMITTED никогда не оставляют одновременно лайк и дизлайк.
    """
    commit_rows(user_row("author"), user_row("reader"))
    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Title",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        _, comment_id = comment.add(setup_session, article_id, -1, "hello", "author")
        assert comment_id is not None
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")

    for _ in range(15):
        barrier = threading.Barrier(2, timeout=5)

        def _after_select(
            _conn: object,
            _cursor: object,
            statement: str,
            *_rest: object,
            sync_barrier: threading.Barrier = barrier,
        ) -> None:
            if "FROM comments" in statement:
                sync_barrier.wait()

        event.listen(rc_engine, "after_cursor_execute", _after_select)
        try:

            def _worker(kind: str) -> None:
                with Session(rc_engine) as worker_session:
                    status = (
                        comment.like(worker_session, comment_id, "reader")
                        if kind == "like"
                        else comment.dislike(worker_session, comment_id, "reader")
                    )
                    assert not status.is_error
                    worker_session.commit()

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(_worker, "like"),
                    pool.submit(_worker, "dislike"),
                ]
                for future in futures:
                    future.result()
        finally:
            event.remove(rc_engine, "after_cursor_execute", _after_select)

        with Session(rc_engine) as check_session:
            _, is_liked = comment.is_liked(check_session, comment_id, "reader")
            _, is_disliked = comment.is_disliked(check_session, comment_id, "reader")
            _, counts = comment.reaction_counts(check_session, comment_id)
            assert counts is not None
            likes, dislikes = counts
            assert not (is_liked and is_disliked)
            assert likes + dislikes == 1
            assert not comment.remove_like(check_session, comment_id, "reader").is_error
            assert not comment.remove_dislike(
                check_session, comment_id, "reader"
            ).is_error
            check_session.commit()


def test_reaction_type_check_constraint_rejects_invalid_values(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Негативный тест БД: `CHECK`-ограничение в MySQL отклоняет любые значения
    `reaction_type`, кроме `like` и `dislike`, для статей и комментариев.
    """
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO article_reactions (article_id, username, reaction_type) "
                "VALUES (:aid, 'reader', 'invalid')"
            ),
            {"aid": article_id},
        )

    with pytest.raises((IntegrityError, OperationalError)), session.begin_nested():
        session.execute(
            text(
                "INSERT INTO comment_reactions (comment_id, username, reaction_type) "
                "VALUES (:cid, 'reader', 'invalid')"
            ),
            {"cid": comment_id},
        )


def test_remove_reaction_deletes_only_matching_type(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Граничный тест: `remove_like` не удаляет дизлайк, а `remove_dislike`
    не удаляет лайк — ни у статей, ни у комментариев.
    """
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None

    # Статья: дизлайк не снимается через remove_like, лайк — через remove_dislike.
    assert not article.dislike(session, article_id, "reader").is_error
    assert not article.remove_like(session, article_id, "reader").is_error
    assert article.is_disliked(session, article_id, "reader")[1] is True
    assert article.is_liked(session, article_id, "reader")[1] is False

    assert not article.like(session, article_id, "reader").is_error
    assert not article.remove_dislike(session, article_id, "reader").is_error
    assert article.is_liked(session, article_id, "reader")[1] is True
    assert article.is_disliked(session, article_id, "reader")[1] is False

    # Комментарий: та же симметрия.
    assert not comment.dislike(session, comment_id, "reader").is_error
    assert not comment.remove_like(session, comment_id, "reader").is_error
    assert comment.is_disliked(session, comment_id, "reader")[1] is True
    assert comment.is_liked(session, comment_id, "reader")[1] is False

    assert not comment.like(session, comment_id, "reader").is_error
    assert not comment.remove_dislike(session, comment_id, "reader").is_error
    assert comment.is_liked(session, comment_id, "reader")[1] is True
    assert comment.is_disliked(session, comment_id, "reader")[1] is False


def test_comment_from_article_counts_reactions_in_single_snapshot(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    """`comment.from_article` читает лайки и дизлайки комментариев одним SQL-запросом
    в едином MVCC-снимке даже при параллельном переключении реакции под READ COMMITTED.
    """
    commit_rows(user_row("author"), user_row("reader"))
    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Title",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        _, comment_id = comment.add(setup_session, article_id, -1, "hello", "author")
        assert comment_id is not None
        assert not comment.like(setup_session, comment_id, "reader").is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    reaction_count_queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal switched
        lowered = statement.lower()
        if "count(" in lowered and "comment_reactions" in lowered:
            reaction_count_queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    assert not comment.dislike(rival, comment_id, "reader").is_error
                    rival.commit()

    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(bind, "after_cursor_execute", _on_after_execute)
        try:
            status, tree = comment.from_article(rc_session, article_id, "reader")
        finally:
            event.remove(bind, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert tree is not None
    assert len(reaction_count_queries) == 1
    assert switched
    node = tree[0]
    assert node["likes"] == 1
    assert node["dislikes"] == 0
    assert node["rating"] == 1
