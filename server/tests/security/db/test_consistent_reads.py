"""
Тесты согласованного чтения взаимоисключающих реакций (`is_liked`/`is_disliked`)
и связей (`sub_users`/`blocked_users`, `sub_tags`/`blocked_tags`) под
`READ COMMITTED`: единый MVCC-снимок при конкурентном переключении во второй
транзакции, одиночный запрос для одного поля, отсутствие лишних запросов для
гостя и согласованное чтение связей в `GET /articles/personal`.
Спецификация: `REQ-SYS-008`, `REQ-ART-003`, `REQ-ART-004`, `REQ-ART-013`,
`REQ-CMT-002`, `REQ-CMT-003`, `REQ-USR-002`.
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
    lowered = statement.lower()
    return (
        lowered.lstrip().startswith("select")
        and f"from {table_name}" in lowered
        and "count(" not in lowered
        and "group by" not in lowered
    )


def _is_relation_select(statement: str, table_name: str) -> bool:
    lowered = statement.lower()
    return lowered.lstrip().startswith("select") and f"from {table_name}" in lowered


def _run_with_rival_switch(
    db_engine: Engine,
    match_stmt: Callable[[str], bool],
    on_first_select: Callable[[Session], None],
    read_action: Callable[[Session], object],
) -> tuple[object, list[str]]:
    """Выполняет `read_action` под `READ COMMITTED`, переключая состояние во
    второй транзакции сразу после первого совпавшего SELECT.
    """
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    queries: list[str] = []
    switched = False

    def _after(_conn: object, _cur: object, stmt: str, *_rest: object) -> None:
        nonlocal switched
        if match_stmt(stmt):
            queries.append(stmt)
            if not switched:
                switched = True
                with Session(db_engine) as rival:
                    on_first_select(rival)
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _after)
    try:
        with Session(rc_engine) as read_session:
            result = read_action(read_session)
    finally:
        event.remove(rc_engine, "after_cursor_execute", _after)
    return result, queries


@pytest.mark.parametrize("initial", ["like", "dislike"])
def test_article_and_comment_reaction_projections_single_snapshot(
    db_engine: Engine, commit_rows: CommitRows, initial: str
) -> None:
    """`get_article`, `get_article_data`, `previews_by_ids`, `get_comment_data`,
    `comment.get` и `comment.from_article` читают `(is_liked, is_disliked)` одним
    SELECT и никогда не отдают `(True, True)` при конкурентном переключении.
    """
    commit_rows(user_row("author"), user_row("reader"))
    with Session(db_engine) as s:
        aid = article.post(
            s,
            "T",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        _, cid = comment.add(s, aid, -1, "c", "author")
        assert cid is not None
        s.commit()

    def _seed_and_switch(
        kind: str,
    ) -> tuple[Callable[[Session], None], Callable[[Session], None]]:
        def _set(sess: Session, val: str) -> None:
            fn = (
                (article.like if val == "like" else article.dislike)
                if kind == "article"
                else (comment.like if val == "like" else comment.dislike)
            )
            assert not fn(sess, aid if kind == "article" else cid, "reader").is_error

        other = "dislike" if initial == "like" else "like"
        return (lambda s_: _set(s_, initial)), (lambda s_: _set(s_, other))

    # Проверяем все 6 проекций поочерёдно (по одному read_action, чтобы SELECT был 1).
    art_seed, art_flip = _seed_and_switch("article")
    cmt_seed, cmt_flip = _seed_and_switch("comment")

    single_checks: list[
        tuple[
            str,
            Callable[[Session], None],
            Callable[[Session], None],
            Callable[[Session], dict[str, object]],
        ]
    ] = [
        (
            "article_reactions",
            art_seed,
            art_flip,
            lambda rs: backend.get_article(rs, aid, "reader")[1] or {},
        ),
        (
            "article_reactions",
            art_seed,
            art_flip,
            lambda rs: backend.get_article_data(
                rs, aid, "reader", ["is_liked", "is_disliked"]
            )[1]
            or {},
        ),
        (
            "article_reactions",
            art_seed,
            art_flip,
            lambda rs: article.previews_by_ids(rs, [aid], "reader")[aid],
        ),
        (
            "comment_reactions",
            cmt_seed,
            cmt_flip,
            lambda rs: backend.get_comment_data(
                rs, cid, "reader", ["is_liked", "is_disliked"]
            )[1]
            or {},
        ),
        (
            "comment_reactions",
            cmt_seed,
            cmt_flip,
            lambda rs: comment.get(rs, cid, "reader")[1] or {},
        ),
        (
            "comment_reactions",
            cmt_seed,
            cmt_flip,
            lambda rs: (comment.from_article(rs, aid, "reader")[1] or [{}])[0],
        ),
    ]

    for table_name, seed_fn, flip_fn, reader_fn in single_checks:
        with Session(db_engine) as s:
            seed_fn(s)
            s.commit()

        def _match_personal(stmt: str, tbl: str = table_name) -> bool:
            return _is_personal_reaction_select(stmt, tbl)

        data_obj, queries = _run_with_rival_switch(
            db_engine,
            _match_personal,
            flip_fn,
            reader_fn,
        )
        assert isinstance(data_obj, dict)
        assert len(queries) == 1
        assert data_obj["is_liked"] is (initial == "like")
        assert data_obj["is_disliked"] is (initial == "dislike")
        assert not (data_obj["is_liked"] and data_obj["is_disliked"])


def test_reaction_reads_no_reaction_single_flag_and_guest(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    aid = article.post(
        session,
        "T",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, cid = comment.add(session, aid, -1, "c", "author")
    assert cid is not None

    # Без реакции и для гостя -> (False, False); гость не делает SELECT к реакциям.
    for username in ("reader", None):
        st_a, da = backend.get_article_data(
            session, aid, username, ["is_liked", "is_disliked"]
        )
        st_c, dc = backend.get_comment_data(
            session, cid, username, ["is_liked", "is_disliked"]
        )
        assert not st_a.is_error and da == {"is_liked": False, "is_disliked": False}
        assert not st_c.is_error and dc == {"is_liked": False, "is_disliked": False}

    # Одиночные флаги возвращают только запрошенный ключ; гость не трогает БД реакций.
    for flag in ("is_liked", "is_disliked"):
        st_af, d_af = backend.get_article_data(session, aid, "reader", [flag])
        st_cf, d_cf = backend.get_comment_data(session, cid, "reader", [flag])
        assert not st_af.is_error and d_af == {flag: False}
        assert not st_cf.is_error and d_cf == {flag: False}

    queries: list[str] = []

    def _on_exec(_c: object, _cur: object, stmt: str, *_r: object) -> None:
        queries.append(stmt)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _on_exec)
    try:
        backend.get_article_data(session, aid, None, ["is_liked", "is_disliked"])
        backend.get_comment_data(session, cid, None, ["is_liked", "is_disliked"])
    finally:
        event.remove(bind, "before_cursor_execute", _on_exec)
    assert not any(
        _is_personal_reaction_select(q, "article_reactions")
        or _is_personal_reaction_select(q, "comment_reactions")
        for q in queries
    )


@pytest.mark.parametrize("initial", ["sub", "block"])
def test_user_and_tag_relations_single_snapshot_and_personal_feed(
    db_engine: Engine, commit_rows: CommitRows, initial: str
) -> None:
    """`get_user_data` и `feed_get(feed='personal')` читают пары связей
    `user_relations` / `tag_relations` одним SELECT без пересечения списков.
    """
    commit_rows(user_row("reader"), user_row("target"))

    # 1. user_relations (sub_users + blocked_users).
    with Session(db_engine) as s:
        fn = user.sub_user if initial == "sub" else user.block_user
        assert not fn(s, "reader", "target").is_error
        s.commit()
    res_u, q_u = _run_with_rival_switch(
        db_engine,
        lambda stmt: _is_relation_select(stmt, "user_relations"),
        lambda rival: assert_ok_status(
            (user.block_user if initial == "sub" else user.sub_user)(
                rival, "reader", "target"
            )
        ),
        lambda rs: backend.get_user_data(rs, "reader", ["sub_users", "blocked_users"])[
            1
        ],
    )
    assert len(q_u) == 1 and isinstance(res_u, dict)
    assert res_u["sub_users"] == (["target"] if initial == "sub" else [])
    assert res_u["blocked_users"] == ([] if initial == "sub" else ["target"])

    # 2. tag_relations (sub_tags + blocked_tags).
    with Session(db_engine) as s:
        fn_t = user.sub_tag if initial == "sub" else user.block_tag
        assert not fn_t(s, "reader", "rpg").is_error
        s.commit()
    res_t, q_t = _run_with_rival_switch(
        db_engine,
        lambda stmt: _is_relation_select(stmt, "tag_relations"),
        lambda rival: assert_ok_status(
            (user.block_tag if initial == "sub" else user.sub_tag)(
                rival, "reader", "rpg"
            )
        ),
        lambda rs: backend.get_user_data(rs, "reader", ["sub_tags", "blocked_tags"])[1],
    )
    assert len(q_t) == 1 and isinstance(res_t, dict)
    assert res_t["sub_tags"] == (["rpg"] if initial == "sub" else [])
    assert res_t["blocked_tags"] == ([] if initial == "sub" else ["rpg"])

    # 3. feed_get('personal') читает каждую таблицу связей ровно по 1 разу.
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    feed_sql: list[str] = []

    def _rec(_c: object, _cur: object, stmt: str, *_r: object) -> None:
        feed_sql.append(stmt)

    event.listen(rc_engine, "after_cursor_execute", _rec)
    try:
        with Session(rc_engine) as rs:
            st_f, _ = backend.feed_get(rs, "reader", 10, None, "personal", {}, {})
            assert not st_f.is_error
    finally:
        event.remove(rc_engine, "after_cursor_execute", _rec)
    assert sum(_is_relation_select(q, "user_relations") for q in feed_sql) == 1
    assert sum(_is_relation_select(q, "tag_relations") for q in feed_sql) == 1


def assert_ok_status(status: object) -> None:
    assert not getattr(status, "is_error", True)


def test_user_relations_empty_single_list_and_unknown_user(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("reader")
    st, data = backend.get_user_data(
        session, "reader", ["sub_users", "blocked_users", "sub_tags", "blocked_tags"]
    )
    assert not st.is_error and data == {
        "sub_users": [],
        "blocked_users": [],
        "sub_tags": [],
        "blocked_tags": [],
    }
    st_missing, missing_data = backend.get_user_data(
        session, "ghost", ["sub_users", "blocked_users"]
    )
    assert_error_status(
        st_missing, ErrorType.NotFound, "Cannot find user with username: ghost"
    )
    assert missing_data is None
