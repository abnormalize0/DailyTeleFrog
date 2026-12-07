"""
Unit-тесты согласованного подсчёта реакций (likes, dislikes, rating) без
повторных COUNT(*): проверка числа SQL-запросов, отсутствия лишних подзапросов
и согласованности под READ COMMITTED.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager

from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from src import backend
from src.conftest import CommitRows
from src.db import article, comment
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status, user_row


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


def _reaction_count_queries(
    statements: list[str], likes_table: str, dislikes_table: str
) -> list[str]:
    """Возвращает SQL-запросы с COUNT(*) по таблицам лайков/дизлайков."""
    result: list[str] = []
    for stmt in statements:
        lowered = stmt.lower()
        if "count(" in lowered and (
            likes_table in lowered or dislikes_table in lowered
        ):
            result.append(stmt)
    return result


def test_get_article_counts_reactions_in_single_query(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("u1")
    add_user("u2")
    add_user("u3")
    article_id = article.post(session, "Title", {"b": 1}, "author", {"p": 1})
    assert not article.like(session, article_id, "u1").is_error
    assert not article.like(session, article_id, "u2").is_error
    assert not article.dislike(session, article_id, "u3").is_error

    with _capture_sql(session) as sql:
        status, data = backend.get_article(session, article_id, "u1")

    assert not status.is_error
    assert data is not None
    assert data["likes"] == 2
    assert data["dislikes"] == 1
    assert data["rating"] == 1
    assert data["rating"] == int(data["likes"]) - int(data["dislikes"])

    count_queries = _reaction_count_queries(sql, "article_likes", "article_dislikes")
    assert len(count_queries) == 1
    assert "article_likes" in count_queries[0].lower()
    assert "article_dislikes" in count_queries[0].lower()


def test_get_article_data_reaction_query_count_and_consistency(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("u1")
    add_user("u2")
    add_user("u3")
    article_id = article.post(session, "Title", {"b": 1}, "author", {"p": 1})
    assert not article.like(session, article_id, "u1").is_error
    assert not article.like(session, article_id, "u2").is_error
    assert not article.dislike(session, article_id, "u3").is_error

    # Только likes -> одиночный COUNT(*) без article_dislikes.
    with _capture_sql(session) as sql_likes:
        st, data = backend.get_article_data(session, article_id, "u1", ["likes"])
    assert not st.is_error and data == {"likes": 2}
    q_likes = _reaction_count_queries(sql_likes, "article_likes", "article_dislikes")
    assert len(q_likes) == 1
    assert "article_likes" in q_likes[0].lower()
    assert "article_dislikes" not in q_likes[0].lower()

    # Только dislikes -> одиночный COUNT(*) без article_likes.
    with _capture_sql(session) as sql_dislikes:
        st, data = backend.get_article_data(session, article_id, "u1", ["dislikes"])
    assert not st.is_error and data == {"dislikes": 1}
    q_dislikes = _reaction_count_queries(
        sql_dislikes, "article_likes", "article_dislikes"
    )
    assert len(q_dislikes) == 1
    assert "article_dislikes" in q_dislikes[0].lower()
    assert "article_likes" not in q_dislikes[0].lower()

    # Без полей реакций -> 0 COUNT(*) к таблицам реакций.
    with _capture_sql(session) as sql_tags:
        st, data = backend.get_article_data(session, article_id, "u1", ["tags"])
    assert not st.is_error and data == {"tags": []}
    assert _reaction_count_queries(sql_tags, "article_likes", "article_dislikes") == []

    # Любая комбинация с rating или likes+dislikes -> строго 1 SQL-запрос COUNT(*).
    expected_values = {"likes": 2, "dislikes": 1, "rating": 1}
    combos = [
        ["rating"],
        ["likes", "dislikes"],
        ["likes", "rating"],
        ["dislikes", "rating"],
        ["likes", "dislikes", "rating"],
    ]
    for fields in combos:
        with _capture_sql(session) as sql_combo:
            st, data = backend.get_article_data(session, article_id, "u1", fields)
        assert not st.is_error and data is not None
        assert list(data.keys()) == fields
        assert data == {k: expected_values[k] for k in fields}
        q_combo = _reaction_count_queries(
            sql_combo, "article_likes", "article_dislikes"
        )
        assert len(q_combo) == 1
        assert "article_likes" in q_combo[0].lower()
        assert "article_dislikes" in q_combo[0].lower()

    # Негативный случай: несуществующая статья -> NotFound.
    st_missing, data_missing = backend.get_article_data(
        session, 999_999, "u1", ["likes", "dislikes", "rating"]
    )
    assert_error_status(
        st_missing, ErrorType.NotFound, "Cannot find article with id: 999999"
    )
    assert data_missing is None


def test_get_comment_data_reaction_query_count_and_consistency(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("u1")
    add_user("u2")
    add_user("u3")
    article_id = article.post(session, "Title", {"b": 1}, "author", {"p": 1})
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None
    assert not comment.like(session, comment_id, "u1").is_error
    assert not comment.like(session, comment_id, "u2").is_error
    assert not comment.dislike(session, comment_id, "u3").is_error

    # Только likes -> одиночный COUNT(*) без comment_dislikes.
    with _capture_sql(session) as sql_likes:
        st, data = backend.get_comment_data(session, comment_id, "u1", ["likes"])
    assert not st.is_error and data == {"likes": 2}
    q_likes = _reaction_count_queries(sql_likes, "comment_likes", "comment_dislikes")
    assert len(q_likes) == 1
    assert "comment_likes" in q_likes[0].lower()
    assert "comment_dislikes" not in q_likes[0].lower()

    # Только dislikes -> одиночный COUNT(*) без comment_likes.
    with _capture_sql(session) as sql_dislikes:
        st, data = backend.get_comment_data(session, comment_id, "u1", ["dislikes"])
    assert not st.is_error and data == {"dislikes": 1}
    q_dislikes = _reaction_count_queries(
        sql_dislikes, "comment_likes", "comment_dislikes"
    )
    assert len(q_dislikes) == 1
    assert "comment_dislikes" in q_dislikes[0].lower()
    assert "comment_likes" not in q_dislikes[0].lower()

    # Комбинации с rating или likes+dislikes -> строго 1 SQL-запрос COUNT(*).
    expected_values = {"likes": 2, "dislikes": 1, "rating": 1}
    combos = [
        ["rating"],
        ["likes", "dislikes"],
        ["likes", "rating"],
        ["dislikes", "rating"],
        ["likes", "dislikes", "rating"],
    ]
    for fields in combos:
        with _capture_sql(session) as sql_combo:
            st, data = backend.get_comment_data(session, comment_id, "u1", fields)
        assert not st.is_error and data is not None
        assert list(data.keys()) == fields
        assert data == {k: expected_values[k] for k in fields}
        q_combo = _reaction_count_queries(
            sql_combo, "comment_likes", "comment_dislikes"
        )
        assert len(q_combo) == 1
        assert "comment_likes" in q_combo[0].lower()
        assert "comment_dislikes" in q_combo[0].lower()

    # Негативные случаи: несуществующий и удалённый комментарий.
    st_missing, data_missing = backend.get_comment_data(
        session, 999_999, "u1", ["likes", "dislikes", "rating"]
    )
    assert_error_status(
        st_missing, ErrorType.NotFound, "Cannot find comment with id: 999999"
    )
    assert data_missing is None

    assert not comment.delete(session, comment_id, "author").is_error
    with _capture_sql(session) as sql_deleted:
        st_del, data_del = backend.get_comment_data(
            session, comment_id, "u1", ["likes", "dislikes", "rating"]
        )
    assert not st_del.is_error and data_del == {"is_deleted": True}
    assert (
        _reaction_count_queries(sql_deleted, "comment_likes", "comment_dislikes") == []
    )


def test_article_and_comment_rating_single_query(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(session, "Title", {"b": 1}, "author", {"p": 1})
    _, comment_id = comment.add(session, article_id, -1, "hello", "author")
    assert comment_id is not None
    assert not article.like(session, article_id, "reader").is_error
    assert not comment.dislike(session, comment_id, "reader").is_error

    with _capture_sql(session) as art_sql:
        st_a, rating_a = article.rating(session, article_id, check_exists=False)
    assert not st_a.is_error and rating_a == 1
    assert (
        len(_reaction_count_queries(art_sql, "article_likes", "article_dislikes")) == 1
    )

    with _capture_sql(session) as cmt_sql:
        st_c, rating_c = comment.rating(session, comment_id)
    assert not st_c.is_error and rating_c == -1
    assert (
        len(_reaction_count_queries(cmt_sql, "comment_likes", "comment_dislikes")) == 1
    )

    st_art_missing, val_art_missing = article.reaction_counts(session, 0)
    assert_error_status(
        st_art_missing, ErrorType.NotFound, "Cannot find article with id: 0"
    )
    assert val_art_missing is None

    st_cmt_missing, val_cmt_missing = comment.reaction_counts(session, 0)
    assert_error_status(
        st_cmt_missing, ErrorType.NotFound, "Cannot find comment with id: 0"
    )
    assert val_cmt_missing is None


def test_get_article_preview_and_pages_get_single_reaction_query(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("u1")
    add_user("u2")
    article_id = article.post(session, "Title", {"b": 1}, "author", {"p": 1})
    assert not article.like(session, article_id, "u1").is_error
    assert not article.dislike(session, article_id, "u2").is_error

    with _capture_sql(session) as preview_sql:
        st_p, preview = backend.get_article_preview(session, article_id, "u1")
    assert not st_p.is_error and preview is not None
    assert preview["likes"] == 1
    assert preview["dislikes"] == 1
    assert preview["rating"] == 0
    assert (
        len(_reaction_count_queries(preview_sql, "article_likes", "article_dislikes"))
        == 1
    )

    with _capture_sql(session) as feed_sql:
        st_f, pages = backend.pages_get(
            session, "u1", [0], True, "creation_date", "descending", {}, {}, {}
        )
    assert not st_f.is_error and pages is not None
    item = pages[0][0]
    assert item["likes"] == 1
    assert item["dislikes"] == 1
    assert item["rating"] == 0
    assert (
        len(_reaction_count_queries(feed_sql, "article_likes", "article_dislikes")) == 1
    )


def test_reaction_counts_consistent_under_read_committed_concurrent_switch(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    """Под READ COMMITTED переключение лайка на дизлайк другой транзакцией
    не должно приводить к противоречивому ответу (likes - dislikes != rating
    или двойному учёту одного пользователя).
    """
    commit_rows(user_row("author"), user_row("reader"))
    with Session(db_engine) as setup_session:
        article_id = article.post(setup_session, "Title", {"b": 1}, "author", {"p": 1})
        assert not article.like(setup_session, article_id, "reader").is_error
        _, comment_id = comment.add(setup_session, article_id, -1, "hello", "author")
        assert comment_id is not None
        assert not comment.like(setup_session, comment_id, "reader").is_error
        setup_session.commit()

    switched_article = False

    def switch_article_after_first_reaction_query(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal switched_article
        lowered = statement.lower()
        if not switched_article and "count(" in lowered and "article_likes" in lowered:
            switched_article = True
            with Session(db_engine) as rival:
                assert not article.dislike(rival, article_id, "reader").is_error
                rival.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(
            bind, "after_cursor_execute", switch_article_after_first_reaction_query
        )
        try:
            st, data = backend.get_article_data(
                rc_session, article_id, "reader", ["likes", "dislikes", "rating"]
            )
        finally:
            event.remove(
                bind, "after_cursor_execute", switch_article_after_first_reaction_query
            )

    assert switched_article
    assert not st.is_error and data is not None
    assert data["likes"] == 1
    assert data["dislikes"] == 0
    assert data["rating"] == 1
    assert data["rating"] == int(data["likes"]) - int(data["dislikes"])

    switched_comment = False

    def switch_comment_after_first_reaction_query(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal switched_comment
        lowered = statement.lower()
        if not switched_comment and "count(" in lowered and "comment_likes" in lowered:
            switched_comment = True
            with Session(db_engine) as rival:
                assert not comment.dislike(rival, comment_id, "reader").is_error
                rival.commit()

    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(
            bind, "after_cursor_execute", switch_comment_after_first_reaction_query
        )
        try:
            st_c, data_c = backend.get_comment_data(
                rc_session, comment_id, "reader", ["likes", "dislikes", "rating"]
            )
        finally:
            event.remove(
                bind, "after_cursor_execute", switch_comment_after_first_reaction_query
            )

    assert switched_comment
    assert not st_c.is_error and data_c is not None
    assert data_c["likes"] == 1
    assert data_c["dislikes"] == 0
    assert data_c["rating"] == 1
    assert data_c["rating"] == int(data_c["likes"]) - int(data_c["dislikes"])
