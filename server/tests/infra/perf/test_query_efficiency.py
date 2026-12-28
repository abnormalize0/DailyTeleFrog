"""
Тесты эффективности и согласованности SQL-запросов: отсутствие полных вычиток
`Article`/`User`, отсутствие загрузки `articles.body` в ленте и `/data`, O(1)
пакетная сборка ленты и авторов комментариев, подсчёт реакций одним SQL-запросом
и пропуск мягко удалённых сущностей под `READ COMMITTED`.
Спецификация: `REQ-ART-004`, `REQ-ART-006`, `REQ-CMT-003`, `REQ-CMT-004`,
`REQ-USR-002`, `REQ-USR-009`, `decisions/0002`, `decisions/0026`.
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
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "huge"}],
        "frog",
        {"text": "p", "image": ""},
    )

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
            [{"type": "text", "content": "large-body-content"}],
            author_name,
            {"text": title, "image": ""},
        )
        assert not article.add_tags(session, [tag], aid).is_error
        return aid

    first_id = create_article("author", "First", "news")
    assert not article.like(session, first_id, "viewer").is_error
    _, comment_id = comment.add(session, first_id, -1, "visible", "viewer")
    assert comment_id is not None

    with _capture_sql(session) as sql_one:
        status_one, feed_one = backend.feed_get(
            session, "viewer", 5, None, "new", {}, {}
        )
    assert not status_one.is_error
    assert feed_one is not None
    articles_one = feed_one["articles"]
    assert isinstance(articles_one, list)
    assert len(articles_one) == 1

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
        status_five, feed_five = backend.feed_get(
            session, "viewer", 5, None, "new", {}, {}
        )
    assert not status_five.is_error
    assert feed_five is not None
    articles_five = feed_five["articles"]
    assert isinstance(articles_five, list)
    assert len(articles_five) == 5

    # Число запросов O(1): для 5 статей не больше, чем для 1 статьи.
    assert len(sql_five) == len(sql_one)
    assert all("articles.body" not in stmt for stmt in sql_one + sql_five)

    by_id = {item["id"]: item for item in articles_five}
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


def test_feed_get_skips_article_soft_deleted_between_id_fetch_and_preview(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("author"), user_row("viewer"))
    with Session(db_engine) as setup_session:
        a1 = article.post(
            setup_session,
            "Will Delete",
            [{"type": "text", "content": "1"}],
            "author",
            {"text": "p1", "image": ""},
        )
        a2 = article.post(
            setup_session,
            "Stays Alive",
            [{"type": "text", "content": "2"}],
            "author",
            {"text": "p2", "image": ""},
        )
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
            status, feed = backend.feed_get(
                rc_session,
                "viewer",
                5,
                None,
                "new",
                {},
                {},
            )
        finally:
            event.remove(bind, "after_cursor_execute", delete_a1_after_id_select)

    assert deleted_once
    assert not status.is_error
    assert feed is not None
    articles = feed["articles"]
    assert isinstance(articles, list)
    assert [item["id"] for item in articles] == [a2]


def test_get_article_preview_and_data_avoid_body_and_redundant_checks(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("viewer")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "secret-body"}],
        "author",
        {"text": "ok", "image": ""},
    )
    assert not article.add_tags(session, ["tag1"], article_id).is_error

    with _capture_sql(session) as preview_sql:
        previews = article.previews_by_ids(session, [article_id], "viewer")
    assert article_id in previews
    assert previews[article_id]["id"] == article_id
    assert all("articles.body" not in stmt for stmt in preview_sql)

    # Негативный сценарий: несуществующая статья в previews_by_ids -> пустой словарь.
    assert article.previews_by_ids(session, [999_999], "viewer") == {}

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
    assert full_data["body"] == [{"type": "text", "content": "secret-body"}]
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


def _selects_from(statements: list[str], table: str) -> list[str]:
    """Возвращает SELECT-запросы, обращающиеся к указанной таблице."""
    needle = f"FROM {table}"
    return [
        stmt
        for stmt in statements
        if stmt.lstrip().upper().startswith("SELECT") and needle in stmt
    ]


def test_user_single_query_existence_reads_and_updates(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    # Регистрируем пользователя без avatar и description (NULL в БД), чтобы
    # проверить отличие NULL-колонки от отсутствующей строки.
    assert not user.add_user(
        session,
        username="minimal",
        nickname="Minimal",
        password="Password1!",
        email="minimal@test.test",
    ).is_error

    # Чтение скалярных полей пользователя (get_scalar_fields) — строго 1 SELECT.
    with _capture_sql(session) as sql:
        status, scalar_vals = user.get_scalar_fields(
            session,
            "frog",
            ["email", "nickname", "description", "avatar", "creation_date"],
        )
    assert not status.is_error
    assert scalar_vals is not None
    assert len(_selects_from(sql, "users")) == 1

    # Граничный случай: NULL в колонках avatar/description -> OK и None за 1 SELECT.
    with _capture_sql(session) as sql:
        status, null_vals = user.get_scalar_fields(
            session, "minimal", ["avatar", "description"]
        )
    assert not status.is_error
    assert null_vals == {"avatar": None, "description": None}
    assert len(_selects_from(sql, "users")) == 1

    # Аутентификация по username — строго 1 SELECT (без лишнего is_user_not_exist).
    with _capture_sql(session) as sql:
        authed = user.authenticate(session, "Password1!", username="minimal")
    assert authed == "minimal"
    assert len(_selects_from(sql, "users")) == 1

    # Обновления одиночной строки User — по 1 SELECT по users.username.
    with _capture_sql(session) as sql:
        assert not user.change_password(session, "NewPass2!", "minimal").is_error
    assert len(_selects_from(sql, "users")) == 1

    with _capture_sql(session) as sql:
        assert not user.update_nickname(session, "minimal", "Minimal2").is_error
    assert len(_selects_from(sql, "users")) == 1

    with _capture_sql(session) as sql:
        assert not user.update_description(session, "minimal", "desc").is_error
    assert len(_selects_from(sql, "users")) == 1

    with _capture_sql(session) as sql:
        assert not user.update_avatar(session, "minimal", "https://a.test/1").is_error
    assert len(_selects_from(sql, "users")) == 1

    # update_email делает 1 SELECT пользователя + 1 SELECT проверки занятости email.
    with _capture_sql(session) as sql:
        assert not user.update_email(session, "minimal", "min2@test.test").is_error
    assert len(_selects_from(sql, "users")) == 2

    # _set_user_relation / _remove_user_relation проверяют обоих за 1 SELECT.
    for rel_op in (user.sub_user, user.block_user, user.unblock_user, user.unsub_user):
        with _capture_sql(session) as sql:
            assert not rel_op(session, "frog", "toad").is_error
        assert len(_selects_from(sql, "users")) == 1

    # Граничный случай: подписка на себя -> Forbidden за 1 SELECT.
    with _capture_sql(session) as sql:
        self_status = user.sub_user(session, "frog", "frog")
    assert_error_status(
        self_status, ErrorType.Forbidden, "User cannot subscribe to or block themselves"
    )
    assert len(_selects_from(sql, "users")) == 1

    # Мягкое удаление пользователя — 1 SELECT.
    with _capture_sql(session) as sql:
        assert not user.delete(session, "minimal").is_error
    assert len(_selects_from(sql, "users")) == 1

    # Негативный случай: мягко удалённый пользователь -> NotFound за 1 SELECT.
    with _capture_sql(session) as sql:
        del_status, del_val = user.get_scalar_fields(session, "minimal", ["email"])
    assert_error_status(
        del_status, ErrorType.NotFound, "Cannot find user with username: minimal"
    )
    assert del_val is None
    assert len(_selects_from(sql, "users")) == 1

    with _capture_sql(session) as sql:
        upd_status = user.update_nickname(session, "minimal", "Ghost")
    assert_error_status(
        upd_status, ErrorType.NotFound, "Cannot find user with username: minimal"
    )
    assert len(_selects_from(sql, "users")) == 1

    with _capture_sql(session) as sql:
        auth_res = user.authenticate(session, "NewPass2!", username="minimal")
    assert auth_res is None
    assert len(_selects_from(sql, "users")) == 1


def test_article_single_query_existence_reactions(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    with _capture_sql(session) as sql:
        assert not article.like(session, article_id, "reader").is_error
    assert len(_selects_from(sql, "articles")) == 1

    with _capture_sql(session) as sql:
        assert not article.dislike(session, article_id, "reader").is_error
    assert len(_selects_from(sql, "articles")) == 1

    # Негативный случай: реакция на свою статью -> Forbidden за 1 SELECT.
    with _capture_sql(session) as sql:
        own_status = article.like(session, article_id, "author")
    assert_error_status(
        own_status,
        ErrorType.Forbidden,
        "User cannot like or dislike their own article",
    )
    assert len(_selects_from(sql, "articles")) == 1

    # Негативный случай: мягко удалённая статья -> NotFound за 1 SELECT.
    assert not article.delete(session, article_id, "author").is_error
    with _capture_sql(session) as sql:
        deleted_status = article.dislike(session, article_id, "reader")
    assert_error_status(
        deleted_status,
        ErrorType.NotFound,
        f"Cannot find article with id: {article_id}",
    )
    assert len(_selects_from(sql, "articles")) == 1


def test_comment_single_query_existence_reactions_and_date(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("commenter")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "commenter")
    assert comment_id is not None

    with _capture_sql(session) as sql:
        assert not comment.like(session, comment_id, "reader").is_error
    assert len(_selects_from(sql, "comments")) == 1

    with _capture_sql(session) as sql:
        assert not comment.dislike(session, comment_id, "reader").is_error
    assert len(_selects_from(sql, "comments")) == 1

    with _capture_sql(session) as sql:
        date_status, date_header = comment.get_status_and_creation_date(
            session, comment_id
        )
    assert not date_status.is_error
    assert date_header is not None
    assert date_header[0] is False
    assert isinstance(date_header[1], int)
    assert len(sql) == 1
    assert len(_selects_from(sql, "comments")) == 1
    assert sum("articles" in stmt.lower() for stmt in sql) == 1

    # Граничный случай: для гостя (username=None) is_liked/is_disliked не ходят в БД.
    with _capture_sql(session) as sql:
        st_l, val_l = comment.is_liked(session, comment_id, None)
        st_d, val_d = comment.is_disliked(session, comment_id, None)
    assert not st_l.is_error and val_l is False
    assert not st_d.is_error and val_d is False
    assert sql == []

    # Негативный случай: реакция на свой комментарий -> Forbidden за 1 SELECT.
    with _capture_sql(session) as sql:
        own_status = comment.like(session, comment_id, "commenter")
    assert_error_status(
        own_status,
        ErrorType.Forbidden,
        "User cannot like or dislike their own comment",
    )
    assert len(_selects_from(sql, "comments")) == 1

    # Негативный случай: комментарий удалённой статьи -> NotFound за 1 SELECT.
    assert not article.delete(session, article_id, "author").is_error
    with _capture_sql(session) as sql:
        hidden_status, hidden_header = comment.get_status_and_creation_date(
            session, comment_id
        )
    assert_error_status(
        hidden_status,
        ErrorType.NotFound,
        f"Cannot find comment with id: {comment_id}",
    )
    assert hidden_header is None
    assert len(sql) == 1
    assert len(_selects_from(sql, "comments")) == 1
    assert sum("articles" in stmt.lower() for stmt in sql) == 1


def test_get_article_computes_comments_count_without_count_query(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("commenter")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    _, root_id = comment.add(session, article_id, -1, "root", "author")
    assert root_id is not None
    _, deleted_id = comment.add(session, article_id, root_id, "deleted", "commenter")
    assert deleted_id is not None
    _, reply_id = comment.add(session, article_id, deleted_id, "reply", "commenter")
    assert reply_id is not None
    assert not comment.delete(session, deleted_id, "author").is_error

    with _capture_sql(session) as sql:
        status, full_data = backend.get_article(session, article_id, "author")

    assert not status.is_error
    assert full_data is not None
    # В дереве 3 узла, из них 1 удалённый (заглушка) и 2 активных.
    assert full_data["comments_count"] == 2
    assert all(
        not ("count(" in stmt.lower() and "from comments" in stmt.lower())
        for stmt in sql
    )


def test_article_delete_avoids_body_and_updates_without_full_load(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("other")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "huge-body-payload"}],
        "author",
        {"text": "ok", "image": ""},
    )

    # Негативный случай: чужую статью удалить нельзя, body при проверке не читается.
    with _capture_sql(session) as forbidden_sql:
        forbidden_status = article.delete(session, article_id, "other")
    assert_error_status(
        forbidden_status,
        ErrorType.Forbidden,
        "User cannot delete someone else's article",
    )
    assert len(_selects_from(forbidden_sql, "articles")) == 1
    assert all("articles.body" not in stmt for stmt in forbidden_sql)

    # Успешное удаление: 1 SELECT без body + UPDATE без загрузки ORM-объекта.
    with _capture_sql(session) as delete_sql:
        assert not article.delete(session, article_id, "author").is_error
    assert len(_selects_from(delete_sql, "articles")) == 1
    assert all("articles.body" not in stmt for stmt in delete_sql)
    assert any(
        stmt.lstrip().upper().startswith("UPDATE ARTICLES") for stmt in delete_sql
    )

    # Идемпотентный повтор автором: OK, без загрузки body и без лишнего UPDATE.
    with _capture_sql(session) as repeat_sql:
        assert not article.delete(session, article_id, "author").is_error
    assert len(_selects_from(repeat_sql, "articles")) == 1
    assert all("articles.body" not in stmt for stmt in repeat_sql)
    assert not any(
        stmt.lstrip().upper().startswith("UPDATE ARTICLES") for stmt in repeat_sql
    )

    # Посторонний на удалённой статье получает 404 без чтения body.
    with _capture_sql(session) as hidden_sql:
        hidden_status = article.delete(session, article_id, "other")
    assert_error_status(
        hidden_status, ErrorType.NotFound, f"Cannot find article with id: {article_id}"
    )
    assert all("articles.body" not in stmt for stmt in hidden_sql)


def test_comment_add_parent_check_fetches_only_id(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("reader")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, root_id = comment.add(session, article_id, -1, "root text", "author")
    assert root_id is not None

    with _capture_sql(session) as reply_sql:
        status, reply_id = comment.add(
            session, article_id, root_id, "reply text", "reader"
        )
    assert not status.is_error
    assert reply_id is not None
    comment_selects = _selects_from(reply_sql, "comments")
    assert len(comment_selects) == 1
    assert "comments.text" not in comment_selects[0]
    assert "comments.id" in comment_selects[0]

    # Негативный случай: несуществующий parent_id -> 422, и тоже без чтения text.
    with _capture_sql(session) as missing_sql:
        missing_status, missing_id = comment.add(
            session, article_id, 999_999, "orphan", "reader"
        )
    assert_error_status(
        missing_status,
        ErrorType.InvalidParameters,
        "Cannot find comment with id: 999999",
    )
    assert missing_id is None
    missing_selects = _selects_from(missing_sql, "comments")
    assert len(missing_selects) == 1
    assert "comments.text" not in missing_selects[0]


def test_get_comment_data_single_existence_check_and_negative_cases(
    session: Session, add_user: Callable[[str], str]
) -> None:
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
    _, comment_id = comment.add(session, article_id, -1, "hello", "commenter")
    assert comment_id is not None
    assert not comment.like(session, comment_id, "viewer").is_error

    all_comment_fields = [
        "likes",
        "dislikes",
        "rating",
        "creation_date",
        "is_liked",
        "is_disliked",
    ]
    with _capture_sql(session) as data_sql:
        status, data = backend.get_comment_data(
            session, comment_id, "viewer", all_comment_fields
        )
    assert not status.is_error
    assert data is not None
    assert list(data.keys()) == all_comment_fields
    assert data["likes"] == 1
    assert data["dislikes"] == 0
    assert data["rating"] == 1
    assert isinstance(data["creation_date"], int)
    assert data["is_liked"] is True
    assert data["is_disliked"] is False
    # Проверка существования, статуса удаления и creation_date — за один SELECT.
    assert len(_selects_from(data_sql, "comments")) == 1

    # Негативный случай 1: мягко удалённый комментарий -> заглушка за 1 SELECT.
    assert not comment.delete(session, comment_id, "author").is_error
    with _capture_sql(session) as deleted_sql:
        del_status, del_data = backend.get_comment_data(
            session, comment_id, "viewer", all_comment_fields
        )
    assert not del_status.is_error
    assert del_data == {"is_deleted": True}
    assert len(_selects_from(deleted_sql, "comments")) == 1

    # Негативный случай 2: несуществующий комментарий -> 404 за 1 SELECT.
    with _capture_sql(session) as missing_sql:
        miss_status, miss_data = backend.get_comment_data(
            session, 999_999, "viewer", all_comment_fields
        )
    assert_error_status(
        miss_status, ErrorType.NotFound, "Cannot find comment with id: 999999"
    )
    assert miss_data is None
    assert len(_selects_from(missing_sql, "comments")) == 1

    # Негативный случай 3: комментарий удалённой статьи -> 404 за 1 SELECT.
    assert not article.delete(session, article_id, "author").is_error
    with _capture_sql(session) as hidden_sql:
        hidden_status, hidden_data = backend.get_comment_data(
            session, comment_id, "viewer", all_comment_fields
        )
    assert_error_status(
        hidden_status, ErrorType.NotFound, f"Cannot find comment with id: {comment_id}"
    )
    assert hidden_data is None
    assert len(_selects_from(hidden_sql, "comments")) == 1


def test_get_comment_data_matches_status_and_creation_date_without_extra_reads(
    session: Session, add_user: Callable[[str], str]
) -> None:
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
    _, comment_id = comment.add(session, article_id, -1, "hello", "commenter")
    assert comment_id is not None
    assert not comment.like(session, comment_id, "viewer").is_error

    with _capture_sql(session) as direct_sql:
        direct_status, direct_header = comment.get_status_and_creation_date(
            session, comment_id
        )
    assert not direct_status.is_error and direct_header is not None
    assert direct_header[0] is False
    expected_date = direct_header[1]
    assert len(direct_sql) == 1
    assert len(_selects_from(direct_sql, "comments")) == 1
    assert sum("articles" in stmt.lower() for stmt in direct_sql) == 1

    # Запрос только creation_date: ровно 1 обращение к comments и 1 JOIN articles.
    with _capture_sql(session) as date_only_sql:
        date_only_status, date_only_data = backend.get_comment_data(
            session, comment_id, "viewer", ["creation_date"]
        )
    assert not date_only_status.is_error
    assert date_only_data == {"creation_date": expected_date}
    assert len(date_only_sql) == 1
    assert len(_selects_from(date_only_sql, "comments")) == 1
    assert sum("articles" in stmt.lower() for stmt in date_only_sql) == 1

    # Запрос creation_date вместе с реакциями: по-прежнему 1 обращение к
    # comments/articles.
    with _capture_sql(session) as multi_sql:
        multi_status, multi_data = backend.get_comment_data(
            session,
            comment_id,
            "viewer",
            ["creation_date", "likes", "dislikes", "rating", "is_liked", "is_disliked"],
        )
    assert not multi_status.is_error
    assert multi_data == {
        "creation_date": expected_date,
        "likes": 1,
        "dislikes": 0,
        "rating": 1,
        "is_liked": True,
        "is_disliked": False,
    }
    assert len(_selects_from(multi_sql, "comments")) == 1
    assert sum("articles" in stmt.lower() for stmt in multi_sql) == 1


def _reaction_count_queries(statements: list[str], table_name: str) -> list[str]:
    return [s for s in statements if "count(" in s.lower() and table_name in s.lower()]


def test_reaction_counts_single_query_and_read_committed_consistency(
    session: Session,
    add_user: Callable[[str], str],
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    """REQ-ART-003, REQ-ART-004, REQ-ART-006, REQ-CMT-003, REQ-USR-009:
    счётчики реакций (likes/dislikes/rating) в get_article, get_article_data,
    get_comment_data, previews_by_ids и feed_get вычисляются за 1 SQL-запрос
    и остаются согласованными (`rating == likes - dislikes`) под READ COMMITTED.
    """
    for u in ("rc_author", "rc_u1", "rc_u2", "rc_u3"):
        add_user(u)
    aid = article.post(
        session,
        "T",
        [{"type": "text", "content": "b"}],
        "rc_author",
        {"text": "p", "image": ""},
    )
    _, cid = comment.add(session, aid, -1, "c", "rc_author")
    assert cid is not None
    for u in ("rc_u1", "rc_u2"):
        assert not article.like(session, aid, u).is_error
        assert not comment.like(session, cid, u).is_error
    assert not article.dislike(session, aid, "rc_u3").is_error
    assert not comment.dislike(session, cid, "rc_u3").is_error

    with _capture_sql(session) as sql_art:
        st, d_art = backend.get_article(session, aid, "rc_u1")
    assert not st.is_error and d_art is not None
    assert (d_art["likes"], d_art["dislikes"], d_art["rating"]) == (2, 1, 1)
    assert len(_reaction_count_queries(sql_art, "article_reactions")) == 1

    with _capture_sql(session) as sql_ad:
        st_ad, d_ad = backend.get_article_data(
            session, aid, None, ["likes", "dislikes", "rating"]
        )
    assert not st_ad.is_error and d_ad == {"likes": 2, "dislikes": 1, "rating": 1}
    assert len(_reaction_count_queries(sql_ad, "article_reactions")) == 1

    with _capture_sql(session) as sql_cd:
        st_cd, d_cd = backend.get_comment_data(
            session, cid, None, ["likes", "dislikes", "rating"]
        )
    assert not st_cd.is_error and d_cd == {"likes": 2, "dislikes": 1, "rating": 1}
    assert len(_reaction_count_queries(sql_cd, "comment_reactions")) == 1

    with _capture_sql(session) as sql_feed:
        st_f, d_f = backend.feed_get(session, None, 10, None, "new", {}, {})
    assert not st_f.is_error and d_f is not None
    assert len(_reaction_count_queries(sql_feed, "article_reactions")) == 1

    # Конкурентное переключение под READ COMMITTED не нарушает likes + dislikes == 1.
    session.rollback()
    commit_rows(user_row("sw_author"), user_row("sw_voter"))
    with Session(db_engine) as s:
        sw_aid = article.post(
            s,
            "T",
            [{"type": "text", "content": "b"}],
            "sw_author",
            {"text": "p", "image": ""},
        )
        assert not article.like(s, sw_aid, "sw_voter").is_error
        s.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    seen_counts: list[str] = []
    flipped = False

    def _after(_c: object, _cur: object, stmt: str, *_r: object) -> None:
        nonlocal flipped
        if "count(" in stmt.lower() and "article_reactions" in stmt.lower():
            seen_counts.append(stmt)
            if not flipped:
                flipped = True
                with Session(db_engine) as rival:
                    assert not article.dislike(rival, sw_aid, "sw_voter").is_error
                    rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _after)
    try:
        with Session(rc_engine) as rs:
            st_r, d_r = backend.get_article_data(
                rs, sw_aid, None, ["likes", "dislikes", "rating"]
            )
    finally:
        event.remove(rc_engine, "after_cursor_execute", _after)
    assert not st_r.is_error and d_r is not None
    assert len(seen_counts) == 1
    likes_val, dislikes_val, rating_val = d_r["likes"], d_r["dislikes"], d_r["rating"]
    assert (
        isinstance(likes_val, int)
        and isinstance(dislikes_val, int)
        and isinstance(rating_val, int)
    )
    assert likes_val + dislikes_val == 1
    assert rating_val == likes_val - dislikes_val


def test_comment_authors_o1_queries_empty_skip_and_read_committed_delete(
    session: Session,
    add_user: Callable[[str], str],
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    """REQ-CMT-004: авторы комментариев загружаются за O(1) SQL-запросов,
    при отсутствии активных комментариев таблицы users/реакций не опрашиваются,
    а конкурентное удаление комментария под READ COMMITTED сохраняет author_preview.
    """
    add_user("ca_author")
    for idx in range(5):
        add_user(f"ca_u{idx}")

    # Пустая статья и статья только с заглушками -> 0 SELECT к users и реакциям.
    empty_aid = article.post(
        session,
        "Empty",
        [{"type": "text", "content": "b"}],
        "ca_author",
        {"text": "p", "image": ""},
    )
    with _capture_sql(session) as sql_empty:
        st_e, tree_e = comment.from_article(session, empty_aid, "ca_u0")
    assert not st_e.is_error and tree_e == []
    assert not _selects_from(sql_empty, "users")
    assert not _selects_from(sql_empty, "comment_reactions")

    _, stub_cid = comment.add(session, empty_aid, -1, "bye", "ca_u0")
    assert (
        stub_cid is not None
        and not comment.delete(session, stub_cid, "ca_author").is_error
    )
    with _capture_sql(session) as sql_stubs:
        st_s, tree_s = comment.from_article(session, empty_aid, "ca_u0")
    assert not st_s.is_error and tree_s is not None and len(tree_s) == 1
    assert not _selects_from(sql_stubs, "users")
    assert not _selects_from(sql_stubs, "comment_reactions")

    # 1 vs 5 разных авторов -> константное число запросов к users (ровно 1).
    aid = article.post(
        session,
        "Many",
        [{"type": "text", "content": "b"}],
        "ca_author",
        {"text": "p", "image": ""},
    )
    for idx in range(5):
        assert not comment.add(session, aid, -1, f"msg-{idx}", f"ca_u{idx}")[0].is_error
    with _capture_sql(session) as sql_many:
        st_m, tree_m = comment.from_article(session, aid, "ca_u0")
    assert not st_m.is_error and tree_m is not None and len(tree_m) == 5
    assert len(_selects_from(sql_many, "users")) == 1

    # Конкурентное удаление комментария между чтением comments и users (RC).
    session.rollback()
    commit_rows(user_row("rc_art_auth"), user_row("rc_cmt_auth"))
    with Session(db_engine) as s:
        rc_aid = article.post(
            s,
            "RC",
            [{"type": "text", "content": "b"}],
            "rc_art_auth",
            {"text": "p", "image": ""},
        )
        _, rc_cid = comment.add(s, rc_aid, -1, "live", "rc_cmt_auth")
        assert rc_cid is not None
        s.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    deleted_mid = False

    def _after_comments(_c: object, _cur: object, stmt: str, *_r: object) -> None:
        nonlocal deleted_mid
        if not deleted_mid and "from comments" in stmt.lower():
            deleted_mid = True
            with Session(db_engine) as rival:
                assert not comment.delete(rival, rc_cid, "rc_art_auth").is_error
                rival.commit()

    event.listen(rc_engine, "after_cursor_execute", _after_comments)
    try:
        with Session(rc_engine) as rs:
            st_rc, tree_rc = comment.from_article(rs, rc_aid, None)
    finally:
        event.remove(rc_engine, "after_cursor_execute", _after_comments)
    assert not st_rc.is_error and tree_rc is not None and len(tree_rc) == 1
    author_preview = tree_rc[0]["author_preview"]
    assert isinstance(author_preview, dict)
    assert author_preview["username"] == "rc_cmt_auth"
