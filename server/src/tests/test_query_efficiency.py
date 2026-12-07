"""
Unit-тесты на эффективность SQL-запросов: отсутствие полных вычиток Article/User
при проверке существования, отсутствие загрузки articles.body в ленте и метаданных,
O(1) пакетная сборка ленты и пропуск мягко удалённых статей под READ COMMITTED.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager

from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from src import backend
from src.conftest import CommitRows
from src.db import article, comment, user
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


def test_is_article_not_exist_fetches_only_id(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    article_id = article.post(session, "Title", {"blocks": ["huge"]}, "frog", {})

    with _capture_sql(session) as sql:
        assert not article.is_article_not_exist(session, article_id)

    assert len(sql) == 1
    assert "articles.body" not in sql[0]
    assert "articles.title" not in sql[0]
    assert "articles.id" in sql[0]


def test_is_user_not_exist_fetches_only_username(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    with _capture_sql(session) as sql_by_name:
        assert not user.is_user_not_exist(session, username="frog")
    with _capture_sql(session) as sql_by_email:
        assert not user.is_user_not_exist(session, email="frog@test.test")

    for queries in (sql_by_name, sql_by_email):
        assert len(queries) == 1
        assert "users.description" not in queries[0]
        assert "users.avatar" not in queries[0]
        assert "users.password" not in queries[0]
        assert "users.username" in queries[0]


def test_pages_get_uses_constant_query_count_and_no_body(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("deleted_author")
    add_user("viewer")

    def create_article(author_name: str, title: str, tag: str) -> int:
        aid = article.post(
            session,
            title,
            {"blocks": ["large-body-content"]},
            author_name,
            {"lead": title},
        )
        assert not article.add_tags(session, [tag], aid).is_error
        return aid

    first_id = create_article("author", "First", "news")
    assert not article.like(session, first_id, "viewer").is_error
    _, comment_id = comment.add(session, first_id, -1, "visible", "viewer")
    assert comment_id is not None

    with _capture_sql(session) as sql_one:
        status_one, pages_one = backend.pages_get(
            session, "viewer", [0], True, "creation_date", "descending", {}, {}, {}
        )
    assert not status_one.is_error
    assert pages_one is not None
    assert len(pages_one[0]) == 1

    # Добавляем ещё 4 статьи (итого 5), в том числе от удалённого автора,
    # с дизлайком и удалённым комментарием.
    second_id = create_article("deleted_author", "Second", "reviews")
    assert not article.dislike(session, second_id, "viewer").is_error
    _, deleted_cid = comment.add(session, second_id, -1, "removed", "viewer")
    assert deleted_cid is not None
    assert not comment.delete(session, deleted_cid, "deleted_author").is_error
    assert not user.delete(session, "deleted_author").is_error

    create_article("author", "Third", "guides")
    create_article("author", "Fourth", "guides")
    create_article("author", "Fifth", "news")

    with _capture_sql(session) as sql_five:
        status_five, pages_five = backend.pages_get(
            session, "viewer", [0], True, "creation_date", "descending", {}, {}, {}
        )
    assert not status_five.is_error
    assert pages_five is not None
    assert len(pages_five[0]) == 5

    # Число запросов O(1): для 5 статей не больше, чем для 1 статьи.
    assert len(sql_five) == len(sql_one)
    assert all("articles.body" not in stmt for stmt in sql_one + sql_five)

    by_id = {item["id"]: item for item in pages_five[0]}
    assert by_id[first_id]["likes"] == 1
    assert by_id[first_id]["dislikes"] == 0
    assert by_id[first_id]["rating"] == 1
    assert by_id[first_id]["comments_count"] == 1
    assert by_id[first_id]["is_liked"] is True
    assert by_id[first_id]["is_disliked"] is False
    assert by_id[first_id]["tags"] == ["news"]

    assert by_id[second_id]["author_preview"] == {"is_deleted": True}
    assert by_id[second_id]["likes"] == 0
    assert by_id[second_id]["dislikes"] == 1
    assert by_id[second_id]["rating"] == -1
    assert by_id[second_id]["comments_count"] == 0
    assert by_id[second_id]["is_liked"] is False
    assert by_id[second_id]["is_disliked"] is True
    assert by_id[second_id]["tags"] == ["reviews"]


def test_pages_get_skips_article_soft_deleted_between_id_fetch_and_preview(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("author"), user_row("viewer"))
    with Session(db_engine) as setup_session:
        a1 = article.post(setup_session, "Will Delete", {"b": 1}, "author", {"p": 1})
        a2 = article.post(setup_session, "Stays Alive", {"b": 2}, "author", {"p": 2})
        setup_session.commit()

    deleted_once = False

    def delete_a1_after_id_select(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal deleted_once
        if not deleted_once and "SELECT articles.id" in statement:
            deleted_once = True
            with Session(db_engine) as rival:
                assert not article.delete(rival, a1, "author").is_error
                rival.commit()

    # Сервер работает на READ COMMITTED (см. shared.py), поэтому проверяем
    # именно этот уровень изоляции: вторая выборка видит коммит мягкого удаления.
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(bind, "after_cursor_execute", delete_a1_after_id_select)
        try:
            status, pages = backend.pages_get(
                rc_session,
                "viewer",
                [0],
                True,
                "creation_date",
                "descending",
                {},
                {},
                {},
            )
        finally:
            event.remove(bind, "after_cursor_execute", delete_a1_after_id_select)

    assert deleted_once
    assert not status.is_error
    assert pages is not None
    assert [item["id"] for item in pages[0]] == [a2]


def test_get_article_preview_and_data_avoid_body_and_redundant_checks(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("viewer")
    article_id = article.post(
        session, "Title", {"blocks": ["secret-body"]}, "author", {"lead": "ok"}
    )
    assert not article.add_tags(session, ["tag1"], article_id).is_error

    with _capture_sql(session) as preview_sql:
        status_prev, preview = backend.get_article_preview(
            session, article_id, "viewer"
        )
    assert not status_prev.is_error
    assert preview is not None
    assert preview["id"] == article_id
    assert all("articles.body" not in stmt for stmt in preview_sql)

    # Негативный сценарий: несуществующая статья в get_article_preview -> 404.
    status_missing, missing_prev = backend.get_article_preview(
        session, 999_999, "viewer"
    )
    assert_error_status(
        status_missing, ErrorType.NotFound, "Cannot find article with id: 999999"
    )
    assert missing_prev is None

    all_article_fields = [
        "likes",
        "dislikes",
        "rating",
        "comments_count",
        "creation_date",
        "tags",
        "is_liked",
        "is_disliked",
    ]
    with _capture_sql(session) as data_sql:
        status_data, data = backend.get_article_data(
            session, article_id, "viewer", all_article_fields
        )
    assert not status_data.is_error
    assert data is not None
    assert list(data.keys()) == all_article_fields
    assert all("articles.body" not in stmt for stmt in data_sql)
    articles_table_queries = [stmt for stmt in data_sql if "FROM articles" in stmt]
    assert len(articles_table_queries) == 1

    with _capture_sql(session) as full_sql:
        status_full, full_data = backend.get_article(session, article_id, "viewer")
    assert not status_full.is_error
    assert full_data is not None
    assert full_data["body"] == {"blocks": ["secret-body"]}
    full_articles_queries = [stmt for stmt in full_sql if "FROM articles" in stmt]
    assert len(full_articles_queries) == 1


def test_get_user_data_single_select_for_scalars_and_no_redundant_checks(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    scalar_fields = ["avatar", "nickname", "email", "description", "creation_date"]

    with _capture_sql(session) as scalar_sql:
        status_sc, data_sc = backend.get_user_data(session, "frog", scalar_fields)
    assert not status_sc.is_error
    assert data_sc is not None
    assert list(data_sc.keys()) == scalar_fields
    assert len(scalar_sql) == 1

    all_fields = [
        "avatar",
        "name_history",
        "sub_tags",
        "blocked_tags",
        "sub_users",
        "blocked_users",
        "nickname",
        "email",
        "description",
        "creation_date",
        "rating",
    ]
    with _capture_sql(session) as all_sql:
        status_all, data_all = backend.get_user_data(session, "frog", all_fields)
    assert not status_all.is_error
    assert data_all is not None
    assert list(data_all.keys()) == all_fields
    users_table_queries = [stmt for stmt in all_sql if "FROM users" in stmt]
    assert len(users_table_queries) == 1
