"""
Компактные unit-тесты доменной оркестрации `app/backend.py` на реальной MySQL:
аутентификация, отзыв токенов, проверка пароля при мутациях аккаунта, публикация
с дублирующимися тегами, дедупликация `requested_data` и граничные ошибки.
"""

from collections.abc import Generator
from contextlib import contextmanager

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import backend
from app.db import article, auth, comment, scheme, user
from app.request_status import ErrorType
from app.tests.helpers import assert_error_status

PASSWORD = "password"


@pytest.fixture
def registered_username(session: Session) -> str:
    status = user.add_user(
        session, "frog", "frog", PASSWORD, "frog@test.test", None, None
    )
    assert not status.is_error
    return "frog"


@contextmanager
def _capture_sql(session: Session) -> Generator[list[str], None, None]:
    statements: list[str] = []

    def _on_execute(_conn: object, _cur: object, stmt: str, *_rest: object) -> None:
        statements.append(stmt)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", _on_execute)
    try:
        yield statements
    finally:
        event.remove(bind, "before_cursor_execute", _on_execute)


def test_login_refresh_logout_and_token_isolation(
    session: Session, registered_username: str
) -> None:
    # Вход по username (регистронезависимо) и email + очистка просроченных токенов.
    expired_raw = "expired_tok_raw"
    session.add(
        scheme.AccessToken(
            token=auth.hash_token(expired_raw),
            username=registered_username,
            expires_at=1,
        )
    )
    session.flush()
    status, tokens = backend.login(
        session, {"username": "FROG", "email": "", "password": PASSWORD}
    )
    assert not status.is_error and tokens is not None
    assert auth.resolve_access_token(session, expired_raw)[1] is None
    assert auth.resolve_access_token(session, tokens["access_token"])[1] == "frog"

    status, email_tokens = backend.login(
        session, {"username": "", "email": "frog@test.test", "password": PASSWORD}
    )
    assert not status.is_error and email_tokens is not None

    # Ошибочный логин (неверный пароль / несуществующий) — единый InvalidCredentials.
    for creds in (
        {"username": "frog", "email": "", "password": "wrong"},
        {"username": "nobody", "email": "", "password": PASSWORD},
    ):
        st, tok = backend.login(session, creds)
        assert_error_status(
            st, ErrorType.InvalidCredentials, "Incorrect login or password"
        )
        assert tok is None

    # Refresh ротирует токен и отклоняет повторное использование.
    st, rotated = backend.refresh_session(session, tokens["refresh_token"])
    assert not st.is_error and rotated is not None
    st_reuse, _ = backend.refresh_session(session, tokens["refresh_token"])
    assert_error_status(st_reuse, ErrorType.InvalidToken, "Missing or invalid token")

    # Logout чужого refresh_token запрещён и не трогает свой access_token.
    assert not user.add_user(
        session, "toad", "toad", PASSWORD, "toad@test.test", None, None
    ).is_error
    toad_refresh = auth.create_refresh_token(session, "toad")
    st_other = backend.logout(
        session, registered_username, rotated["access_token"], toad_refresh
    )
    assert_error_status(
        st_other, ErrorType.Forbidden, "Cannot revoke another user's refresh token"
    )
    assert auth.resolve_access_token(session, rotated["access_token"])[1] == "frog"

    # Свой logout отзывает пару, не трогая чужие сессии.
    assert not backend.logout(
        session, registered_username, rotated["access_token"], rotated["refresh_token"]
    ).is_error
    assert auth.resolve_access_token(session, rotated["access_token"])[1] is None
    assert auth.resolve_access_token(session, email_tokens["access_token"])[1] == "frog"


def test_account_mutations_check_password_and_revoke_tokens(
    session: Session, registered_username: str
) -> None:
    access = auth.create_access_token(session, registered_username)

    assert_error_status(
        backend.change_email(session, "wrong", "new@test.test", registered_username),
        ErrorType.Forbidden,
        "Incorrect password",
    )
    assert not backend.change_email(
        session, PASSWORD, "new@test.test", registered_username
    ).is_error
    assert auth.resolve_access_token(session, access)[1] == registered_username

    assert_error_status(
        backend.change_password(session, "wrong", "newpass123", registered_username),
        ErrorType.Forbidden,
        "Incorrect password",
    )
    assert not backend.change_password(
        session, PASSWORD, "newpass123", registered_username
    ).is_error
    assert auth.resolve_access_token(session, access)[1] is None
    assert user.check_password(session, "newpass123", username=registered_username)

    access2 = auth.create_access_token(session, registered_username)
    assert_error_status(
        backend.delete_user(session, "wrong", registered_username),
        ErrorType.Forbidden,
        "Incorrect password",
    )
    assert not backend.delete_user(session, "newpass123", registered_username).is_error
    assert auth.resolve_access_token(session, access2)[1] is None
    st_del, _ = backend.login(
        session,
        {"username": registered_username, "email": "", "password": "newpass123"},
    )
    assert_error_status(
        st_del, ErrorType.InvalidCredentials, "Incorrect login or password"
    )


def test_content_errors_dedup_and_empty_requested_data(
    session: Session, registered_username: str
) -> None:
    # Дубликаты тегов при публикации возвращают InvalidParameters.
    st_dup, aid = backend.post_article(
        session,
        registered_username,
        "Title",
        [{"type": "text", "content": "body"}],
        {"text": "p", "image": ""},
        ["rpg", "RPG"],
    )
    assert_error_status(
        st_dup, ErrorType.InvalidParameters, "Article tags must be unique"
    )
    assert aid is None
    session.rollback()
    assert not user.add_user(
        session, "frog", "frog", PASSWORD, "frog@test.test", None, None
    ).is_error

    # Ошибки несуществующих сущностей и заглушка удалённого комментария.
    assert_error_status(
        backend.update_user_info(session, "nobody", {"nickname": "x"}),
        ErrorType.NotFound,
        "Cannot find user with username: nobody",
    )
    assert_error_status(
        backend.add_comment(session, 999, -1, "hi", registered_username)[0],
        ErrorType.NotFound,
        "Cannot find article with id: 999",
    )
    assert_error_status(
        backend.get_article(session, 999, None)[0],
        ErrorType.NotFound,
        "Cannot find article with id: 999",
    )
    assert_error_status(
        backend.get_article_data(session, 999, None, ["likes"])[0],
        ErrorType.NotFound,
        "Cannot find article with id: 999",
    )
    assert_error_status(
        backend.get_comment_data(session, 999, None, ["likes"])[0],
        ErrorType.NotFound,
        "Cannot find comment with id: 999",
    )
    assert_error_status(
        backend.get_user_data(session, "nobody", [])[0],
        ErrorType.NotFound,
        "Cannot find user with username: nobody",
    )
    st_empty, empty_data = backend.get_user_data(session, registered_username, [])
    assert not st_empty.is_error and empty_data == {}

    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        registered_username,
        {"text": "p", "image": ""},
    )
    st_c, comment_id = comment.add(session, article_id, -1, "hi", registered_username)
    assert not st_c.is_error and comment_id is not None

    # Дедупликация requested_data не умножает SQL-запросы.
    with _capture_sql(session) as sql:
        st_u, data_u = backend.get_user_data(
            session, registered_username, ["rating", "rating", "nickname", "nickname"]
        )
    assert not st_u.is_error and data_u == {"rating": 0, "nickname": "frog"}
    assert sum("article_reactions" in q for q in sql) == 1

    assert not comment.delete(session, comment_id, registered_username).is_error
    st_stub, stub_data = backend.get_comment_data(
        session, comment_id, None, ["likes", "creation_date"]
    )
    assert not st_stub.is_error and stub_data == {"is_deleted": True}
    assert session.query(scheme.Comment).filter_by(id=comment_id).one().is_deleted
