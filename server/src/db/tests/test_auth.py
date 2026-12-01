"""
Этот файл служит для хранения unit-тестов src/db/auth.py на настоящей MySQL. Здесь
проверяется истечение токенов: e2e-тест не может его вызвать, потому что по HTTP
срок жизни токена не изменить, а часа ждать нельзя.
"""

import time
from collections.abc import Callable

import pytest
from sqlalchemy.orm import Session

from src import config
from src.db import auth, scheme
from src.request_status import ErrorType, Status
from src.tests.helpers import assert_error_status

TOKEN_KINDS = [
    (scheme.AccessToken, auth.create_access_token, auth.resolve_access_token),
    (scheme.RefreshToken, auth.create_refresh_token, auth.resolve_refresh_token),
]


def test_generate_token_fits_column() -> None:
    # Длина колонки String(64) зависит от этого значения.
    assert len(auth._generate_token()) == 64


def test_token_lifetimes(session: Session, add_user: Callable[[str], str]) -> None:
    add_user("frog")
    now = round(time.time() * 1000)

    access = auth.create_access_token(session, "frog")
    refresh = auth.create_refresh_token(session, "frog")

    access_row = session.get(scheme.AccessToken, access)
    refresh_row = session.get(scheme.RefreshToken, refresh)
    assert access_row is not None
    assert refresh_row is not None
    assert access_row.expires_at - now == pytest.approx(
        config.access_token_lifetime_ms, abs=5000
    )
    assert refresh_row.expires_at - now == pytest.approx(
        config.refresh_token_lifetime_ms, abs=5000
    )


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_resolve_valid_token(
    session: Session,
    add_user: Callable[[str], str],
    model: type[scheme.AccessToken] | type[scheme.RefreshToken],
    create: Callable[[Session, str], str],
    resolve: Callable[[Session, str], tuple[Status, str | None]],
) -> None:
    add_user("frog")
    token = create(session, "frog")

    status, username = resolve(session, token)

    assert not status.is_error
    assert username == "frog"


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_expired_token_is_rejected(
    session: Session,
    add_user: Callable[[str], str],
    model: type[scheme.AccessToken] | type[scheme.RefreshToken],
    create: Callable[[Session, str], str],
    resolve: Callable[[Session, str], tuple[Status, str | None]],
) -> None:
    add_user("frog")
    token = create(session, "frog")
    row = session.get(model, token)
    assert isinstance(row, (scheme.AccessToken, scheme.RefreshToken))
    row.expires_at = round(time.time() * 1000) - 1
    session.flush()

    status, username = resolve(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None
    # Метод ответит ошибкой, и удаление на этом пути всё равно откатилось бы.
    assert session.query(model).count() == 1


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_delete_expired_tokens(
    session: Session,
    add_user: Callable[[str], str],
    model: type[scheme.AccessToken] | type[scheme.RefreshToken],
    create: Callable[[Session, str], str],
    resolve: Callable[[Session, str], tuple[Status, str | None]],
) -> None:
    add_user("frog")
    add_user("toad")
    expired = create(session, "frog")
    active = create(session, "frog")
    foreign_expired = create(session, "toad")
    past = round(time.time() * 1000) - 1
    expired_row = session.get(model, expired)
    foreign_row = session.get(model, foreign_expired)
    assert isinstance(expired_row, (scheme.AccessToken, scheme.RefreshToken))
    assert isinstance(foreign_row, (scheme.AccessToken, scheme.RefreshToken))
    expired_row.expires_at = past
    foreign_row.expires_at = past
    session.flush()

    auth.delete_expired_tokens(session, "frog")

    remaining: set[str] = set()
    for row in session.query(model).all():
        assert isinstance(row, (scheme.AccessToken, scheme.RefreshToken))
        remaining.add(row.token)
    assert remaining == {active, foreign_expired}


@pytest.mark.parametrize("token", ["", "unknown"])
def test_resolve_missing_token(session: Session, token: str) -> None:
    status, username = auth.resolve_access_token(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None


def test_token_kinds_are_not_interchangeable(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    access = auth.create_access_token(session, "frog")
    refresh = auth.create_refresh_token(session, "frog")

    for status, _ in (
        auth.resolve_refresh_token(session, access),
        auth.resolve_access_token(session, refresh),
    ):
        assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")


def test_revoke_token(session: Session, add_user: Callable[[str], str]) -> None:
    add_user("frog")
    access = auth.create_access_token(session, "frog")
    refresh = auth.create_refresh_token(session, "frog")

    auth.revoke_access_token(session, access)
    auth.revoke_refresh_token(session, refresh)
    # Повторный отзыв молчит: logout не должен падать на уже отозванном токене.
    auth.revoke_access_token(session, access)
    auth.revoke_refresh_token(session, refresh)

    assert session.query(scheme.AccessToken).count() == 0
    assert session.query(scheme.RefreshToken).count() == 0


def test_revoke_all_tokens_touches_only_this_user(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    auth.create_access_token(session, "frog")
    auth.create_refresh_token(session, "frog")
    toad_access = auth.create_access_token(session, "toad")
    toad_refresh = auth.create_refresh_token(session, "toad")

    auth.revoke_all_tokens(session, "frog")

    assert [row.token for row in session.query(scheme.AccessToken)] == [toad_access]
    assert [row.token for row in session.query(scheme.RefreshToken)] == [toad_refresh]


def test_tokens_normalize_username_to_lowercase(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    access = auth.create_access_token(session, "FROG")
    refresh = auth.create_refresh_token(session, "FROG")

    access_row = session.get(scheme.AccessToken, access)
    refresh_row = session.get(scheme.RefreshToken, refresh)
    assert access_row is not None
    assert refresh_row is not None
    assert access_row.username == "frog"
    assert refresh_row.username == "frog"
    assert auth.resolve_access_token(session, access)[1] == "frog"
    assert auth.resolve_refresh_token(session, refresh)[1] == "frog"

    # Legacy-запись со смешанным регистром в БД тоже отдаётся в нижнем регистре.
    future = round(time.time() * 1000) + 60_000
    session.add(
        scheme.AccessToken(token="legacy_a", username="FROG", expires_at=future)
    )
    session.add(
        scheme.RefreshToken(token="legacy_r", username="FROG", expires_at=future)
    )
    session.flush()
    assert auth.resolve_access_token(session, "legacy_a")[1] == "frog"
    assert auth.resolve_refresh_token(session, "legacy_r")[1] == "frog"

    # delete_expired_tokens и revoke_all_tokens нормализуют переданный username.
    access_row.expires_at = 1
    session.flush()
    auth.delete_expired_tokens(session, "FROG")
    assert session.get(scheme.AccessToken, access) is None

    auth.revoke_all_tokens(session, "FROG")
    assert session.query(scheme.AccessToken).count() == 0
    assert session.query(scheme.RefreshToken).count() == 0


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_deleted_user_token_is_rejected(
    session: Session,
    add_user: Callable[[str], str],
    model: type[scheme.AccessToken] | type[scheme.RefreshToken],
    create: Callable[[Session, str], str],
    resolve: Callable[[Session, str], tuple[Status, str | None]],
) -> None:
    add_user("frog")
    token = create(session, "frog")
    user_row = session.get(scheme.User, "frog")
    assert user_row is not None
    user_row.is_deleted = True
    session.flush()

    status, username = resolve(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None


def test_get_refresh_token_owner(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    frog_refresh = auth.create_refresh_token(session, "frog")
    toad_refresh = auth.create_refresh_token(session, "toad")
    toad_expired = auth.create_refresh_token(session, "toad")
    expired_row = session.get(scheme.RefreshToken, toad_expired)
    assert expired_row is not None
    expired_row.expires_at = round(time.time() * 1000) - 1
    future = round(time.time() * 1000) + 60_000
    session.add(
        scheme.RefreshToken(token="legacy_r", username="FROG", expires_at=future)
    )
    session.flush()

    assert auth.get_refresh_token_owner(session, frog_refresh) == "frog"
    assert auth.get_refresh_token_owner(session, toad_refresh) == "toad"
    # Просроченная строка всё ещё принадлежит пользователю, пока не удалена.
    assert auth.get_refresh_token_owner(session, toad_expired) == "toad"
    assert auth.get_refresh_token_owner(session, "legacy_r") == "frog"
    assert auth.get_refresh_token_owner(session, "unknown") is None
    assert auth.get_refresh_token_owner(session, "") is None
