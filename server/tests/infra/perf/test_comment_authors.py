"""
Этот файл служит для хранения unit-тестов согласованности и эффективности
выборки авторов комментариев в `src/db/comment.py::from_article` и
`src/backend.py::get_article` на настоящей MySQL.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager

from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from src import backend
from src.conftest import CommitRows
from src.db import article, comment, user
from src.tests.helpers import user_row


@contextmanager
def _capture_sql_with_params(
    session: Session,
) -> Generator[list[tuple[str, object]], None, None]:
    """Собирает пары `(sql, parameters)` всех запросов в сессии.

    Args:
        session: сессия SQLAlchemy.

    Returns:
        Контекстный менеджер со списком `(statement, parameters)`.
    """
    captured: list[tuple[str, object]] = []
    bind = session.get_bind()

    def _after_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        captured.append((statement, parameters))

    event.listen(bind, "after_cursor_execute", _after_execute)
    try:
        yield captured
    finally:
        event.remove(bind, "after_cursor_execute", _after_execute)


def _user_queries(captured: list[tuple[str, object]]) -> list[tuple[str, object]]:
    """Отбирает SQL-запросы, читающие таблицу `users`.

    Args:
        captured: список `(statement, parameters)` из `_capture_sql_with_params`.

    Returns:
        Подсписок запросов с `FROM users`.
    """
    return [(stmt, params) for stmt, params in captured if "FROM users" in stmt]


def _param_values(parameters: object) -> list[object]:
    """Возвращает плоский список значений bind-параметров SQLAlchemy-запроса.

    Args:
        parameters: словарь или последовательность параметров курсора.

    Returns:
        Список переданных значений параметров.
    """
    if isinstance(parameters, dict):
        return list(parameters.values())
    if isinstance(parameters, (list, tuple)):
        return list(parameters)
    return []


def test_from_article_keeps_active_author_when_comment_deleted_between_reads(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    """При удалении единственного комментария между выборками активный автор
    остаётся активным, а реально удалённый аккаунт — обезличенным.
    """
    alice_row = user_row("alice")
    alice_row.nickname = "Alice"
    alice_row.avatar = "https://example.com/alice.png"
    alice_row.description = "Active commenter"
    commit_rows(user_row("author"), alice_row, user_row("deleted_author"))

    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Title",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        status, alice_cid = comment.add(
            setup_session, article_id, -1, "alice single comment", "alice"
        )
        assert not status.is_error and alice_cid is not None
        status, deleted_author_cid = comment.add(
            setup_session, article_id, -1, "from deleted account", "deleted_author"
        )
        assert not status.is_error and deleted_author_cid is not None
        assert not user.delete(setup_session, "deleted_author").is_error
        setup_session.commit()

    deleted_once = False

    def delete_alice_comment_after_nodes_fetch(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal deleted_once
        if not deleted_once and "SELECT comments.author_username" in statement:
            deleted_once = True
            with Session(db_engine) as rival:
                assert not comment.delete(rival, alice_cid, "author").is_error
                rival.commit()

    # Сервер работает под READ COMMITTED: второй запрос в той же транзакции
    # видит коммит мягкого удаления комментария из параллельной транзакции.
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(
            bind, "after_cursor_execute", delete_alice_comment_after_nodes_fetch
        )
        try:
            status, tree = comment.from_article(rc_session, article_id)
        finally:
            event.remove(
                bind, "after_cursor_execute", delete_alice_comment_after_nodes_fetch
            )

    assert deleted_once
    assert not status.is_error
    assert tree is not None
    by_id = {node["id"]: node for node in tree}

    alice_node = by_id[alice_cid]
    assert alice_node["is_deleted"] is False
    assert alice_node["text"] == "alice single comment"
    assert alice_node["author_preview"] == {
        "username": "alice",
        "nickname": "Alice",
        "avatar": "https://example.com/alice.png",
        "description": "Active commenter",
        "is_deleted": False,
    }

    deleted_author_node = by_id[deleted_author_cid]
    assert deleted_author_node["is_deleted"] is False
    assert deleted_author_node["text"] == "from deleted account"
    assert deleted_author_node["author_preview"] == {"is_deleted": True}

    # В следующей транзакции удалённый комментарий уже отдаётся заглушкой.
    with Session(rc_engine) as after_session:
        after_status, after_tree = comment.from_article(after_session, article_id)
    assert not after_status.is_error
    assert after_tree is not None
    after_by_id = {node["id"]: node for node in after_tree}
    assert after_by_id[alice_cid]["is_deleted"] is True
    assert "text" not in after_by_id[alice_cid]
    assert "author_preview" not in after_by_id[alice_cid]


def test_get_article_keeps_active_author_when_comment_deleted_between_reads(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    """Сквозная проверка `backend.get_article`: удаление комментария между
    чтением узлов и чтением авторов не превращает активного автора в удалённого.
    """
    alice_row = user_row("alice")
    alice_row.nickname = "Alice"
    alice_row.avatar = "https://example.com/a.png"
    alice_row.description = "Bio"
    commit_rows(user_row("author"), alice_row)

    with Session(db_engine) as setup_session:
        article_id = article.post(
            setup_session,
            "Title",
            [{"type": "text", "content": "b"}],
            "author",
            {"text": "p", "image": ""},
        )
        status, alice_cid = comment.add(
            setup_session, article_id, -1, "article comment", "alice"
        )
        assert not status.is_error and alice_cid is not None
        setup_session.commit()

    deleted_once = False

    def delete_after_comment_rows(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal deleted_once
        if not deleted_once and "SELECT comments.author_username" in statement:
            deleted_once = True
            with Session(db_engine) as rival:
                assert not comment.delete(rival, alice_cid, "author").is_error
                rival.commit()

    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session:
        bind = rc_session.get_bind()
        event.listen(bind, "after_cursor_execute", delete_after_comment_rows)
        try:
            status, data = backend.get_article(rc_session, article_id, None)
        finally:
            event.remove(bind, "after_cursor_execute", delete_after_comment_rows)

    assert deleted_once
    assert not status.is_error
    assert data is not None
    comments_tree = data["comments"]
    assert isinstance(comments_tree, list)
    assert len(comments_tree) == 1
    node = comments_tree[0]
    assert node["id"] == alice_cid
    assert node["is_deleted"] is False
    assert node["text"] == "article comment"
    assert node["author_preview"] == {
        "username": "alice",
        "nickname": "Alice",
        "avatar": "https://example.com/a.png",
        "description": "Bio",
        "is_deleted": False,
    }


def test_from_article_author_query_uses_loaded_ids_and_constant_sql_count(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Выборка авторов опирается на загруженные `author_username` без JOIN
    на `comments`, не дублирует повторяющихся авторов и выполняется за O(1) SQL.
    """
    add_user("author")
    add_user("u0")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    # 1. Один комментарий от одного автора.
    status, c0 = comment.add(session, article_id, -1, "first", "u0")
    assert not status.is_error and c0 is not None

    with _capture_sql_with_params(session) as sql_single:
        st_single, tree_single = comment.from_article(session, article_id)
    assert not st_single.is_error and tree_single is not None
    users_single = _user_queries(sql_single)
    assert len(users_single) == 1
    assert "JOIN comments" not in users_single[0][0]
    assert "users.username IN" in users_single[0][0]
    assert _param_values(users_single[0][1]) == ["u0"]

    # 2. Несколько комментариев от того же автора (повторяющийся автор).
    _, c1 = comment.add(session, article_id, c0, "second", "u0")
    _, c2 = comment.add(session, article_id, -1, "third", "u0")
    assert c1 is not None and c2 is not None

    with _capture_sql_with_params(session) as sql_repeated:
        st_repeated, tree_repeated = comment.from_article(session, article_id)
    assert not st_repeated.is_error and tree_repeated is not None
    assert len(sql_repeated) == len(sql_single)
    users_repeated = _user_queries(sql_repeated)
    assert len(users_repeated) == 1
    assert "JOIN comments" not in users_repeated[0][0]
    assert _param_values(users_repeated[0][1]) == ["u0"]

    # 3. Разные авторы (включая удалённый аккаунт).
    for name in ("u1", "u2", "u3"):
        add_user(name)
        _, cid = comment.add(session, article_id, -1, f"from {name}", name)
        assert cid is not None
    assert not user.delete(session, "u3").is_error

    with _capture_sql_with_params(session) as sql_many:
        st_many, tree_many = comment.from_article(session, article_id)
    assert not st_many.is_error and tree_many is not None
    assert len(sql_many) == len(sql_single)
    users_many = _user_queries(sql_many)
    assert len(users_many) == 1
    assert "JOIN comments" not in users_many[0][0]
    assert "users.username IN" in users_many[0][0]
    assert sorted(str(v) for v in _param_values(users_many[0][1])) == [
        "u0",
        "u1",
        "u2",
        "u3",
    ]
    by_text = {node["text"]: node for node in tree_many}
    assert by_text["from u1"]["author_preview"] == {
        "username": "u1",
        "nickname": "u1_nickname",
        "avatar": None,
        "description": None,
        "is_deleted": False,
    }
    assert by_text["from u3"]["author_preview"] == {"is_deleted": True}


def test_from_article_empty_and_stubs_only_skip_author_query(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Пустое дерево и дерево из одних заглушек не запрашивают `users` и реакции."""
    add_user("author")
    add_user("commenter")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )

    # 1. Пустое дерево.
    with _capture_sql_with_params(session) as sql_empty:
        st_empty, tree_empty = comment.from_article(session, article_id)
    assert not st_empty.is_error
    assert tree_empty == []
    assert _user_queries(sql_empty) == []
    assert not any("comment_reactions" in stmt for stmt, _ in sql_empty)

    # 2. Дерево только из удалённых заглушек (корень + вложенный ответ).
    _, root_id = comment.add(session, article_id, -1, "root", "commenter")
    assert root_id is not None
    _, reply_id = comment.add(session, article_id, root_id, "reply", "commenter")
    assert reply_id is not None
    assert not comment.delete(session, root_id, "author").is_error
    assert not comment.delete(session, reply_id, "author").is_error

    with _capture_sql_with_params(session) as sql_stubs:
        st_stubs, tree_stubs = comment.from_article(session, article_id)
    assert not st_stubs.is_error
    assert tree_stubs is not None
    assert len(tree_stubs) == 1
    assert tree_stubs[0]["id"] == root_id
    assert tree_stubs[0]["is_deleted"] is True
    assert "author_preview" not in tree_stubs[0]
    assert "text" not in tree_stubs[0]
    child_list = tree_stubs[0]["answers"]
    assert isinstance(child_list, list) and len(child_list) == 1
    assert child_list[0]["id"] == reply_id
    assert child_list[0]["is_deleted"] is True
    assert "author_preview" not in child_list[0]
    assert _user_queries(sql_stubs) == []
    assert not any("comment_reactions" in stmt for stmt, _ in sql_stubs)
