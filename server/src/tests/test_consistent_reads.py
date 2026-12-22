"""
Unit-тесты согласованного чтения взаимоисключающих реакций (`is_liked`/`is_disliked`)
и связей (`sub_users`/`blocked_users`, `sub_tags`/`blocked_tags`) под READ COMMITTED:
одиночный MVCC-снимок при переключении во второй транзакции, минимальное чтение
для одиночного поля, отсутствие лишних запросов для гостя и фильтров ленты.
"""

from collections.abc import Callable

import pytest
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from src import backend
from src.conftest import CommitRows
from src.db import article, comment, user
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status, user_row


def _is_personal_reaction_select(statement: str, table_name: str) -> bool:
    """Отличает чтение персональной реакции от агрегатных COUNT/GROUP BY."""
    lowered = statement.lower()
    return (
        lowered.lstrip().startswith("select")
        and f"from {table_name}" in lowered
        and "count(" not in lowered
        and "group by" not in lowered
    )


def _is_relation_select(statement: str, table_name: str) -> bool:
    """Определяет SELECT к таблице связей (`user_relations` / `tag_relations`)."""
    lowered = statement.lower()
    return lowered.lstrip().startswith("select") and f"from {table_name}" in lowered


@pytest.mark.parametrize("initial_reaction", ["like", "dislike"])
def test_get_article_reads_user_reaction_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_reaction: str,
) -> None:
    """`backend.get_article` читает `is_liked` и `is_disliked` одним SELECT
    к `article_reactions` и не возвращает два истинных флага при переключении
    реакции во второй транзакции под READ COMMITTED.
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
        setup_status = (
            article.like(setup_session, article_id, "reader")
            if initial_reaction == "like"
            else article.dislike(setup_session, article_id, "reader")
        )
        assert not setup_status.is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched
        if _is_personal_reaction_select(statement, "article_reactions"):
            queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    rival_status = (
                        article.dislike(rival, article_id, "reader")
                        if initial_reaction == "like"
                        else article.like(rival, article_id, "reader")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            status, data = backend.get_article(read_session, article_id, "reader")
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert data is not None
    assert len(queries) == 1
    assert data["is_liked"] is (initial_reaction == "like")
    assert data["is_disliked"] is (initial_reaction == "dislike")
    assert not (data["is_liked"] and data["is_disliked"])


@pytest.mark.parametrize(
    ("initial_reaction", "requested_data"),
    [
        ("like", ["is_liked", "is_disliked"]),
        ("dislike", ["is_disliked", "is_liked"]),
    ],
)
def test_get_article_data_reads_reaction_flags_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_reaction: str,
    requested_data: list[str],
) -> None:
    """`backend.get_article_data` при запросе обоих флагов читает `article_reactions`
    одним SELECT и не отдаёт оба флага `True` при переключении в обоих направлениях.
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
        setup_status = (
            article.like(setup_session, article_id, "reader")
            if initial_reaction == "like"
            else article.dislike(setup_session, article_id, "reader")
        )
        assert not setup_status.is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched
        if _is_personal_reaction_select(statement, "article_reactions"):
            queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    rival_status = (
                        article.dislike(rival, article_id, "reader")
                        if initial_reaction == "like"
                        else article.like(rival, article_id, "reader")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            status, data = backend.get_article_data(
                read_session, article_id, "reader", requested_data
            )
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert data is not None
    assert len(queries) == 1
    assert data == {
        "is_liked": initial_reaction == "like",
        "is_disliked": initial_reaction == "dislike",
    }


@pytest.mark.parametrize(
    ("initial_reaction", "requested_data"),
    [
        ("like", ["is_liked", "is_disliked"]),
        ("dislike", ["is_disliked", "is_liked"]),
    ],
)
def test_get_comment_data_reads_reaction_flags_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_reaction: str,
    requested_data: list[str],
) -> None:
    """`backend.get_comment_data` при запросе обоих флагов читает `comment_reactions`
    одним SELECT и не отдаёт оба флага `True` при переключении в обоих направлениях.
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
        setup_status = (
            comment.like(setup_session, comment_id, "reader")
            if initial_reaction == "like"
            else comment.dislike(setup_session, comment_id, "reader")
        )
        assert not setup_status.is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched
        if _is_personal_reaction_select(statement, "comment_reactions"):
            queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    rival_status = (
                        comment.dislike(rival, comment_id, "reader")
                        if initial_reaction == "like"
                        else comment.like(rival, comment_id, "reader")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            status, data = backend.get_comment_data(
                read_session, comment_id, "reader", requested_data
            )
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert data is not None
    assert len(queries) == 1
    assert data == {
        "is_liked": initial_reaction == "like",
        "is_disliked": initial_reaction == "dislike",
    }


def test_reaction_reads_no_reaction_single_flag_and_guest(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Граничные случаи AC-01: отсутствие реакции, одиночный флаг, отсутствие
    запросов к персональным реакциям у гостя и при запросе без флагов.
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

    bind = session.get_bind()
    executed: list[str] = []

    def _collect(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        executed.append(statement)

    event.listen(bind, "before_cursor_execute", _collect)
    try:
        # 1. Отсутствие реакции: по 1 запросу на пару флагов, оба False.
        executed.clear()
        status, art_data = backend.get_article_data(
            session, article_id, "reader", ["is_liked", "is_disliked"]
        )
        assert not status.is_error
        assert art_data == {"is_liked": False, "is_disliked": False}
        assert (
            sum(
                1
                for sql in executed
                if _is_personal_reaction_select(sql, "article_reactions")
            )
            == 1
        )

        executed.clear()
        status, com_data = backend.get_comment_data(
            session, comment_id, "reader", ["is_liked", "is_disliked"]
        )
        assert not status.is_error
        assert com_data == {"is_liked": False, "is_disliked": False}
        assert (
            sum(
                1
                for sql in executed
                if _is_personal_reaction_select(sql, "comment_reactions")
            )
            == 1
        )

        # 2. Одиночный флаг: минимальный 1 запрос и ровно один ключ в ответе.
        assert not article.like(session, article_id, "reader").is_error
        assert not comment.dislike(session, comment_id, "reader").is_error

        executed.clear()
        status, single_art = backend.get_article_data(
            session, article_id, "reader", ["is_liked"]
        )
        assert not status.is_error
        assert single_art == {"is_liked": True}
        single_art_sqls = [
            sql
            for sql in executed
            if _is_personal_reaction_select(sql, "article_reactions")
        ]
        assert len(single_art_sqls) == 1
        assert "reaction_type" in single_art_sqls[0].lower()

        executed.clear()
        status, single_com = backend.get_comment_data(
            session, comment_id, "reader", ["is_disliked"]
        )
        assert not status.is_error
        assert single_com == {"is_disliked": True}
        single_com_sqls = [
            sql
            for sql in executed
            if _is_personal_reaction_select(sql, "comment_reactions")
        ]
        assert len(single_com_sqls) == 1
        assert "reaction_type" in single_com_sqls[0].lower()

        # 3. Гость (username=None): 0 персональных запросов к таблицам реакций.
        executed.clear()
        status, guest_article = backend.get_article(session, article_id, None)
        assert not status.is_error
        assert guest_article is not None
        assert guest_article["is_liked"] is False
        assert guest_article["is_disliked"] is False
        assert (
            sum(
                1
                for sql in executed
                if _is_personal_reaction_select(sql, "article_reactions")
                or _is_personal_reaction_select(sql, "comment_reactions")
            )
            == 0
        )

        executed.clear()
        status, guest_art_data = backend.get_article_data(
            session, article_id, None, ["is_liked", "is_disliked"]
        )
        assert not status.is_error
        assert guest_art_data == {"is_liked": False, "is_disliked": False}
        assert (
            sum(
                1
                for sql in executed
                if _is_personal_reaction_select(sql, "article_reactions")
            )
            == 0
        )

        executed.clear()
        status, guest_com_data = backend.get_comment_data(
            session, comment_id, None, ["is_liked", "is_disliked"]
        )
        assert not status.is_error
        assert guest_com_data == {"is_liked": False, "is_disliked": False}
        assert (
            sum(
                1
                for sql in executed
                if _is_personal_reaction_select(sql, "comment_reactions")
            )
            == 0
        )
    finally:
        event.remove(bind, "before_cursor_execute", _collect)


@pytest.mark.parametrize(
    ("initial_relation", "requested_data"),
    [
        ("sub", ["sub_users", "blocked_users"]),
        ("block", ["blocked_users", "sub_users"]),
    ],
)
def test_get_user_data_reads_user_relations_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_relation: str,
    requested_data: list[str],
) -> None:
    """`backend.get_user_data` читает `sub_users` и `blocked_users` за один SELECT
    к `user_relations` и не помещает цель в оба списка при переключении под
    READ COMMITTED.
    """
    commit_rows(user_row("frog"), user_row("toad"))
    with Session(db_engine) as setup_session:
        setup_status = (
            user.sub_user(setup_session, "frog", "toad")
            if initial_relation == "sub"
            else user.block_user(setup_session, "frog", "toad")
        )
        assert not setup_status.is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched
        if _is_relation_select(statement, "user_relations"):
            queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    rival_status = (
                        user.block_user(rival, "frog", "toad")
                        if initial_relation == "sub"
                        else user.sub_user(rival, "frog", "toad")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            status, data = backend.get_user_data(read_session, "frog", requested_data)
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert data is not None
    assert len(queries) == 1
    assert data == {
        "sub_users": ["toad"] if initial_relation == "sub" else [],
        "blocked_users": ["toad"] if initial_relation == "block" else [],
    }


@pytest.mark.parametrize(
    ("initial_relation", "requested_data"),
    [
        ("sub", ["sub_tags", "blocked_tags"]),
        ("block", ["blocked_tags", "sub_tags"]),
    ],
)
def test_get_user_data_reads_tag_relations_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_relation: str,
    requested_data: list[str],
) -> None:
    """`backend.get_user_data` читает `sub_tags` и `blocked_tags` за один SELECT
    к `tag_relations` и не помещает тег в оба списка при переключении под
    READ COMMITTED.
    """
    commit_rows(user_row("frog"))
    with Session(db_engine) as setup_session:
        setup_status = (
            user.sub_tag(setup_session, "frog", "games")
            if initial_relation == "sub"
            else user.block_tag(setup_session, "frog", "games")
        )
        assert not setup_status.is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched
        if _is_relation_select(statement, "tag_relations"):
            queries.append(statement)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    rival_status = (
                        user.block_tag(rival, "frog", "games")
                        if initial_relation == "sub"
                        else user.sub_tag(rival, "frog", "games")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            status, data = backend.get_user_data(read_session, "frog", requested_data)
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert not status.is_error
    assert data is not None
    assert len(queries) == 1
    assert data == {
        "sub_tags": ["games"] if initial_relation == "sub" else [],
        "blocked_tags": ["games"] if initial_relation == "block" else [],
    }


def test_user_relations_empty_single_list_and_unknown_user(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Граничные и негативные случаи AC-02: пустые списки, минимальное чтение
    одного списка и 404 для несуществующего пользователя без запросов к связям.
    """
    add_user("frog")
    add_user("toad")
    bind = session.get_bind()
    executed: list[str] = []

    def _collect(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        executed.append(statement)

    event.listen(bind, "before_cursor_execute", _collect)
    try:
        # Пустые пары: по 1 запросу на таблицу.
        executed.clear()
        status, data = backend.get_user_data(
            session,
            "frog",
            ["sub_users", "blocked_users", "sub_tags", "blocked_tags"],
        )
        assert not status.is_error
        assert data == {
            "sub_users": [],
            "blocked_users": [],
            "sub_tags": [],
            "blocked_tags": [],
        }
        assert (
            sum(1 for sql in executed if _is_relation_select(sql, "user_relations"))
            == 1
        )
        assert (
            sum(1 for sql in executed if _is_relation_select(sql, "tag_relations")) == 1
        )

        # Запрос одного списка: минимальное чтение с фильтром relation_type и
        # без обращения к второй таблице связей.
        assert not user.sub_user(session, "frog", "toad").is_error
        assert not user.block_tag(session, "frog", "spam").is_error

        executed.clear()
        status, only_sub_users = backend.get_user_data(session, "frog", ["sub_users"])
        assert not status.is_error
        assert only_sub_users == {"sub_users": ["toad"]}
        user_rel_sqls = [
            sql for sql in executed if _is_relation_select(sql, "user_relations")
        ]
        assert len(user_rel_sqls) == 1
        assert "relation_type" in user_rel_sqls[0].lower()
        assert (
            sum(1 for sql in executed if _is_relation_select(sql, "tag_relations")) == 0
        )

        executed.clear()
        status, only_blocked_tags = backend.get_user_data(
            session, "frog", ["blocked_tags"]
        )
        assert not status.is_error
        assert only_blocked_tags == {"blocked_tags": ["spam"]}
        tag_rel_sqls = [
            sql for sql in executed if _is_relation_select(sql, "tag_relations")
        ]
        assert len(tag_rel_sqls) == 1
        assert "relation_type" in tag_rel_sqls[0].lower()
        assert (
            sum(1 for sql in executed if _is_relation_select(sql, "user_relations"))
            == 0
        )

        # Негативный тест: несуществующий пользователь -> NotFound, 0 запросов к связям.
        executed.clear()
        status, missing = backend.get_user_data(
            session,
            "nobody",
            ["sub_users", "blocked_users", "sub_tags", "blocked_tags"],
        )
        assert_error_status(
            status, ErrorType.NotFound, "Cannot find user with username: nobody"
        )
        assert missing is None
        assert (
            sum(
                1
                for sql in executed
                if _is_relation_select(sql, "user_relations")
                or _is_relation_select(sql, "tag_relations")
            )
            == 0
        )
    finally:
        event.remove(bind, "before_cursor_execute", _collect)


def test_feed_get_reads_relations_once_when_include_nonsub_false(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    """Аналогичный путь: `article.feed_get` при `include_nonsub=False` читает
    `user_relations` и `tag_relations` по одному разу (единый MVCC-снимок для
    подписок и чёрного списка).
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
        assert not article.add_tags(setup_session, ["games"], article_id).is_error
        assert not user.sub_user(setup_session, "reader", "author").is_error
        assert not user.sub_tag(setup_session, "reader", "games").is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    user_rel_queries: list[str] = []
    tag_rel_queries: list[str] = []
    switched_user = False
    switched_tag = False

    def _on_after_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched_user, switched_tag
        if _is_relation_select(statement, "user_relations"):
            user_rel_queries.append(statement)
            if not switched_user:
                switched_user = True
                with Session(db_engine) as rival:
                    assert not user.block_user(rival, "reader", "author").is_error
                    rival.commit()
        elif _is_relation_select(statement, "tag_relations"):
            tag_rel_queries.append(statement)
            if not switched_tag:
                switched_tag = True
                with Session(db_engine) as rival:
                    assert not user.block_tag(rival, "reader", "games").is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_after_execute)
    try:
        with Session(rc_engine) as read_session:
            article_ids, _, _ = article.feed_get(
                read_session,
                username="reader",
                limit=10,
                cursor=None,
                include_nonsub=False,
                sort_column="creation_date",
                sort_direction="descending",
                include={},
                exclude={},
            )
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_after_execute)

    assert len(user_rel_queries) == 1
    assert len(tag_rel_queries) == 1
    assert article_ids == [article_id]


@pytest.mark.parametrize("initial_reaction", ["like", "dislike"])
def test_analogous_projections_read_user_reactions_in_single_snapshot(
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_reaction: str,
) -> None:
    """Аналогичные проекции (`article.previews_by_ids`, `comment.get`,
    `comment.from_article`) читают персональные флаги реакций за один SELECT
    и не возвращают два истинных флага при переключении под READ COMMITTED.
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
        if initial_reaction == "like":
            assert not article.like(setup_session, article_id, "reader").is_error
            assert not comment.like(setup_session, comment_id, "reader").is_error
        else:
            assert not article.dislike(setup_session, article_id, "reader").is_error
            assert not comment.dislike(setup_session, comment_id, "reader").is_error
        setup_session.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    expected_liked = initial_reaction == "like"
    expected_disliked = initial_reaction == "dislike"

    # 1. article.previews_by_ids
    art_queries: list[str] = []
    switched_art = False

    def _on_art_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched_art
        if _is_personal_reaction_select(statement, "article_reactions"):
            art_queries.append(statement)
            if not switched_art:
                switched_art = True
                with Session(db_engine) as rival:
                    rival_status = (
                        article.dislike(rival, article_id, "reader")
                        if initial_reaction == "like"
                        else article.like(rival, article_id, "reader")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _on_art_execute)
    try:
        with Session(rc_engine) as read_session:
            previews = article.previews_by_ids(read_session, [article_id], "reader")
    finally:
        event.remove(rc_engine, "after_cursor_execute", _on_art_execute)

    assert len(art_queries) == 1
    assert previews[article_id]["is_liked"] is expected_liked
    assert previews[article_id]["is_disliked"] is expected_disliked

    # 2. comment.get и comment.from_article
    com_queries: list[str] = []
    switched_com = False

    def _on_com_execute(
        _conn: object, _cursor: object, statement: str, *_rest: object
    ) -> None:
        nonlocal switched_com
        if _is_personal_reaction_select(statement, "comment_reactions"):
            com_queries.append(statement)
            if not switched_com:
                switched_com = True
                with Session(db_engine) as rival:
                    rival_status = (
                        comment.dislike(rival, comment_id, "reader")
                        if initial_reaction == "like"
                        else comment.like(rival, comment_id, "reader")
                    )
                    assert not rival_status.is_error
                    rival.commit()

    for reader_name in ("get", "from_article"):
        # Возвращаем исходную реакцию комментария перед проверкой каждой проекции.
        with Session(db_engine) as reset_session:
            reset_status = (
                comment.like(reset_session, comment_id, "reader")
                if initial_reaction == "like"
                else comment.dislike(reset_session, comment_id, "reader")
            )
            assert not reset_status.is_error
            reset_session.commit()

        com_queries.clear()
        switched_com = False

        event.listen(rc_engine, "after_cursor_execute", _on_com_execute)
        try:
            with Session(rc_engine) as read_session:
                if reader_name == "get":
                    status, com_item = comment.get(read_session, comment_id, "reader")
                    assert not status.is_error
                    assert com_item is not None
                    node = com_item
                else:
                    status, tree = comment.from_article(
                        read_session, article_id, "reader"
                    )
                    assert not status.is_error
                    assert tree is not None
                    node = tree[0]
        finally:
            event.remove(rc_engine, "after_cursor_execute", _on_com_execute)

        assert len(com_queries) == 1
        assert node["is_liked"] is expected_liked
        assert node["is_disliked"] is expected_disliked
