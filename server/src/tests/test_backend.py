"""
Этот файл служит для хранения unit-тестов src/backend.py на настоящей MySQL: сборки
сценариев из нескольких шагов слоя db и ошибок, которые из них возвращаются.
"""

from collections.abc import Callable

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from src import backend
from src.db import article, auth, comment, scheme, user
from src.request_status import ErrorType, Status
from src.tests.helpers import assert_error_status

PASSWORD = "password"


@pytest.fixture
def registered_username(session: Session) -> str:
    """Регистрирует пользователя с настоящим хешем пароля, нужным для входа.

    Args:
        session: fixture сессии.

    Returns:
        username созданного пользователя.
    """
    user.add_user(session, "frog", "Frog", PASSWORD, "frog@test.test")
    return "frog"


def _credentials(**overrides: str) -> dict[str, str]:
    """Строит параметры входа, как их собирает API-метод через fill_default.

    Args:
        **overrides: поля, заменяющие значения по умолчанию.

    Returns:
        Словарь с полями password, username и email.
    """
    return {"password": PASSWORD, "username": "", "email": "", **overrides}


def test_login_by_username_and_email(
    session: Session, registered_username: str
) -> None:
    for credentials in (
        _credentials(username=registered_username),
        _credentials(email="frog@test.test"),
    ):
        status, tokens = backend.login(session, credentials)

        assert not status.is_error
        assert tokens is not None
        assert (
            auth.resolve_access_token(session, tokens["access_token"])[1]
            == registered_username
        )


@pytest.mark.parametrize(
    "credentials",
    [
        {"username": "frog", "password": "wrong"},
        {"email": "frog@test.test", "password": "wrong"},
        {"username": "nobody"},
        {"email": "nobody@test.test"},
    ],
)
def test_login_failures_look_the_same(
    session: Session, registered_username: str, credentials: dict[str, str]
) -> None:
    # Одинаковый ответ для неверного пароля и неизвестного логина: иначе по
    # сообщению можно было бы перебирать существующие аккаунты.
    status, tokens = backend.login(session, _credentials(**credentials))

    assert_error_status(
        status, ErrorType.InvalidCredentials, "Incorrect login or password"
    )
    assert tokens is None
    assert session.query(scheme.AccessToken).count() == 0


def test_login_to_deleted_account(session: Session, registered_username: str) -> None:
    user.delete(session, registered_username)

    status, _ = backend.login(session, _credentials(username=registered_username))

    assert_error_status(
        status, ErrorType.InvalidCredentials, "Incorrect login or password"
    )


def test_refresh_rotates_token(session: Session, registered_username: str) -> None:
    old_token = auth.create_refresh_token(session, registered_username)

    status, tokens = backend.refresh_session(session, old_token)

    assert not status.is_error
    assert tokens is not None
    assert tokens["refresh_token"] != old_token
    status, tokens = backend.refresh_session(session, old_token)
    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert tokens is None


def test_refresh_removes_expired_tokens(
    session: Session, registered_username: str
) -> None:
    expired = auth.create_refresh_token(session, registered_username)
    expired_row = session.get(scheme.RefreshToken, auth.hash_token(expired))
    assert expired_row is not None
    expired_row.expires_at = 1
    session.flush()
    token = auth.create_refresh_token(session, registered_username)

    status, _ = backend.refresh_session(session, token)

    assert not status.is_error
    assert session.get(scheme.RefreshToken, auth.hash_token(expired)) is None


def test_delete_user_with_wrong_password_changes_nothing(
    session: Session, registered_username: str
) -> None:
    token = auth.create_access_token(session, registered_username)

    status = backend.delete_user(session, "wrong", registered_username)

    assert_error_status(status, ErrorType.Forbidden, "Incorrect password")
    assert not user.is_user_not_exist(session, username=registered_username)
    assert not auth.resolve_access_token(session, token)[0].is_error


def test_delete_user_revokes_tokens(session: Session, registered_username: str) -> None:
    token = auth.create_access_token(session, registered_username)

    assert not backend.delete_user(session, PASSWORD, registered_username).is_error

    assert auth.resolve_access_token(session, token)[0].is_error


def test_change_password_with_wrong_password_changes_nothing(
    session: Session, registered_username: str
) -> None:
    token = auth.create_access_token(session, registered_username)

    status = backend.change_password(session, "wrong", "new", registered_username)

    assert_error_status(status, ErrorType.Forbidden, "Incorrect password")
    assert user.check_password(session, PASSWORD, username=registered_username)[1]
    assert not auth.resolve_access_token(session, token)[0].is_error


def test_change_password_revokes_tokens(
    session: Session, registered_username: str
) -> None:
    token = auth.create_access_token(session, registered_username)

    assert not backend.change_password(
        session, PASSWORD, "new", registered_username
    ).is_error

    assert user.check_password(session, "new", username=registered_username)[1]
    assert auth.resolve_access_token(session, token)[0].is_error


def test_update_user_info_unknown_user_returns_not_found(
    session: Session,
) -> None:
    status = backend.update_user_info(
        session, "nobody", {"nickname": "new", "avatar": "after error"}
    )

    assert_error_status(
        status, ErrorType.NotFound, "Cannot find user with username: nobody"
    )


def test_post_article_rejects_duplicate_tags(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    status, article_id = backend.post_article(
        session,
        "frog",
        "title",
        [{"type": "text", "content": "body"}],
        {"text": "p", "image": ""},
        ["Tag", "tag"],
    )

    assert_error_status(
        status, ErrorType.InvalidParameters, "Article tags must be unique"
    )
    assert status.errors == [
        {"pointer": "/tags", "detail": "must not contain duplicates"}
    ]
    assert article_id is None


def test_add_comment_to_unknown_article(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    status, comment_id = backend.add_comment(session, 0, -1, "text", "frog")

    assert_error_status(status, ErrorType.NotFound, "Cannot find article with id: 0")
    assert comment_id is None


@pytest.mark.parametrize(
    "call",
    [
        lambda session: backend.get_article(session, 0, "frog"),
        lambda session: backend.get_article_data(session, 0, "frog", ["is_liked"]),
    ],
)
def test_reads_of_unknown_article(
    session: Session, call: Callable[[Session], tuple[Status, object]]
) -> None:
    status, data = call(session)

    assert_error_status(status, ErrorType.NotFound, "Cannot find article with id: 0")
    assert data is None


def test_comment_data_of_unknown_comment(session: Session) -> None:
    # is_liked сам по себе не ходит за комментарием и отдал бы False вместо 404.
    status, data = backend.get_comment_data(session, 0, "frog", ["is_liked"])

    assert_error_status(status, ErrorType.NotFound, "Cannot find comment with id: 0")
    assert data is None


def test_comment_data_of_deleted_comment_is_stub(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    article_id = article.post(
        session,
        "t",
        [{"type": "text", "content": "b"}],
        "frog",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "text", "frog")
    assert comment_id is not None
    comment.delete(session, comment_id, "frog")

    status, data = backend.get_comment_data(session, comment_id, "frog", ["likes"])

    assert not status.is_error
    assert data == {"is_deleted": True}


def test_user_data_of_unknown_user(session: Session) -> None:
    status, data = backend.get_user_data(session, "nobody", ["email"])

    assert_error_status(
        status, ErrorType.NotFound, "Cannot find user with username: nobody"
    )
    assert data is None


def test_feed_get_returns_cursor_and_has_more(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    a1 = article.post(
        session,
        "t1",
        [{"type": "text", "content": "b1"}],
        "frog",
        {"text": "p1", "image": ""},
    )
    a2 = article.post(
        session,
        "t2",
        [{"type": "text", "content": "b2"}],
        "frog",
        {"text": "p2", "image": ""},
    )

    status_first, feed_first = backend.feed_get(
        session, None, 1, None, True, "creation_date", "descending", {}, {}
    )
    assert not status_first.is_error
    assert feed_first is not None
    first_articles = feed_first["articles"]
    assert isinstance(first_articles, list)
    assert [item["id"] for item in first_articles] == [a2]
    assert feed_first["has_more"] is True
    next_cursor = feed_first["next_cursor"]
    assert isinstance(next_cursor, str)

    from src.db import article_feed

    cursor = article_feed.decode_cursor(next_cursor, "creation_date", "descending")
    status_second, feed_second = backend.feed_get(
        session, None, 1, cursor, True, "creation_date", "descending", {}, {}
    )
    assert not status_second.is_error
    assert feed_second is not None
    second_articles = feed_second["articles"]
    assert isinstance(second_articles, list)
    assert [item["id"] for item in second_articles] == [a1]
    assert feed_second["has_more"] is False
    assert feed_second["next_cursor"] is None


def test_login_uppercase_username_normalizes_token(
    session: Session, registered_username: str
) -> None:
    status, tokens = backend.login(
        session, _credentials(username=registered_username.upper())
    )

    assert not status.is_error
    assert tokens is not None
    assert (
        auth.resolve_access_token(session, tokens["access_token"])[1]
        == registered_username
    )
    assert (
        auth.resolve_refresh_token(session, tokens["refresh_token"])[1]
        == registered_username
    )


def test_logout_checks_refresh_token_owner(
    session: Session, add_user: Callable[[str], str], registered_username: str
) -> None:
    add_user("toad")
    frog_access = auth.create_access_token(session, registered_username)
    frog_refresh = auth.create_refresh_token(session, registered_username)
    toad_refresh = auth.create_refresh_token(session, "toad")
    toad_expired_refresh = auth.create_refresh_token(session, "toad")
    toad_expired_row = session.get(
        scheme.RefreshToken, auth.hash_token(toad_expired_refresh)
    )
    assert toad_expired_row is not None
    toad_expired_row.expires_at = 1
    session.flush()

    # Чужой refresh_token (как действующий, так и просроченный) отклоняется с 403,
    # а свой access_token при этом не отзывается.
    for foreign_refresh in (toad_refresh, toad_expired_refresh):
        status = backend.logout(
            session, registered_username, frog_access, foreign_refresh
        )
        assert_error_status(
            status, ErrorType.Forbidden, "Cannot revoke another user's refresh token"
        )
        assert not auth.resolve_access_token(session, frog_access)[0].is_error
        assert (
            session.get(scheme.RefreshToken, auth.hash_token(foreign_refresh))
            is not None
        )

    # Свой refresh_token (в том числе при username в верхнем регистре) отзывается.
    status = backend.logout(
        session, registered_username.upper(), frog_access, frog_refresh
    )
    assert not status.is_error
    assert auth.resolve_access_token(session, frog_access)[0].is_error
    assert session.get(scheme.RefreshToken, auth.hash_token(frog_refresh)) is None

    # Отсутствующий refresh_token не мешает отозвать свой access_token.
    second_access = auth.create_access_token(session, registered_username)
    status = backend.logout(session, registered_username, second_access, "missing")
    assert not status.is_error
    assert auth.resolve_access_token(session, second_access)[0].is_error


def test_change_email(
    session: Session, add_user: Callable[[str], str], registered_username: str
) -> None:
    add_user("toad")
    access = auth.create_access_token(session, registered_username)
    refresh = auth.create_refresh_token(session, registered_username)

    # Неверный пароль не меняет email.
    status = backend.change_email(
        session, "wrong", "new@test.test", registered_username
    )
    assert_error_status(status, ErrorType.Forbidden, "Incorrect password")
    assert user.get_scalar_fields(session, registered_username, ["email"])[1] == {
        "email": "frog@test.test"
    }

    # Конфликт с чужим email.
    status = backend.change_email(
        session, PASSWORD, "toad@test.test", registered_username
    )
    assert_error_status(
        status, ErrorType.Conflict, "User with email toad@test.test already exists"
    )
    assert user.get_scalar_fields(session, registered_username, ["email"])[1] == {
        "email": "frog@test.test"
    }

    # Успешная смена email оставляет открытые сессии активными.
    status = backend.change_email(
        session, PASSWORD, "new@test.test", registered_username
    )
    assert not status.is_error
    assert user.get_scalar_fields(session, registered_username, ["email"])[1] == {
        "email": "new@test.test"
    }
    assert not auth.resolve_access_token(session, access)[0].is_error
    assert not auth.resolve_refresh_token(session, refresh)[0].is_error

    # Несуществующий пользователь отклоняется так же, как неверный пароль.
    status = backend.change_email(session, PASSWORD, "x@test.test", "nobody")
    assert_error_status(status, ErrorType.Forbidden, "Incorrect password")


def test_requested_data_deduplicates_sql_queries(
    session: Session,
    add_user: Callable[[str], str],
) -> None:
    add_user("frog")
    article_id = article.post(
        session,
        "Title",
        [{"type": "text", "content": "b"}],
        "frog",
        {"text": "p", "image": ""},
    )
    _, comment_id = comment.add(session, article_id, -1, "hello", "frog")
    assert comment_id is not None

    queries: list[int] = []

    def count_query(*_args: object) -> None:
        queries.append(1)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", count_query)
    try:
        # Проверка get_user_data: повторы в requested_data не умножают SQL-запросы.
        status_single, data_single = backend.get_user_data(
            session, "frog", ["rating", "creation_date"]
        )
        queries_single = len(queries)
        queries.clear()

        status_dup, data_dup = backend.get_user_data(
            session, "frog", ["rating", "creation_date", "rating", "rating"]
        )
        queries_dup = len(queries)
        queries.clear()

        assert not status_single.is_error
        assert not status_dup.is_error
        assert data_dup == data_single
        assert data_dup is not None
        assert list(data_dup.keys()) == ["rating", "creation_date"]
        assert queries_dup == queries_single

        # Проверка get_article_data: повторы в requested_data не умножают SQL-запросы.
        status_single, data_single = backend.get_article_data(
            session, article_id, "frog", ["rating", "likes"]
        )
        queries_single = len(queries)
        queries.clear()

        status_dup, data_dup = backend.get_article_data(
            session, article_id, "frog", ["rating", "likes", "rating", "likes"]
        )
        queries_dup = len(queries)
        queries.clear()

        assert not status_single.is_error
        assert not status_dup.is_error
        assert data_dup == data_single
        assert data_dup is not None
        assert list(data_dup.keys()) == ["rating", "likes"]
        assert queries_dup == queries_single

        # Проверка get_comment_data: повторы в requested_data не умножают SQL-запросы.
        status_single, data_single = backend.get_comment_data(
            session, comment_id, "frog", ["rating", "likes"]
        )
        queries_single = len(queries)
        queries.clear()

        status_dup, data_dup = backend.get_comment_data(
            session, comment_id, "frog", ["rating", "likes", "rating", "rating"]
        )
        queries_dup = len(queries)
    finally:
        event.remove(bind, "before_cursor_execute", count_query)

    assert not status_single.is_error
    assert not status_dup.is_error
    assert data_dup == data_single
    assert data_dup is not None
    assert list(data_dup.keys()) == ["rating", "likes"]
    assert queries_dup == queries_single


def test_user_data_empty_requested_data_checks_user_existence(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("deleted_user")
    assert not user.delete(session, "deleted_user").is_error

    status_ok, data_ok = backend.get_user_data(session, "frog", [])
    assert not status_ok.is_error
    assert data_ok == {}

    status_missing, data_missing = backend.get_user_data(session, "nobody", [])
    assert_error_status(
        status_missing, ErrorType.NotFound, "Cannot find user with username: nobody"
    )
    assert data_missing is None

    status_deleted, data_deleted = backend.get_user_data(session, "DELETED_USER", [])
    assert_error_status(
        status_deleted,
        ErrorType.NotFound,
        "Cannot find user with username: deleted_user",
    )
    assert data_deleted is None
