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
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status

TOKEN_KINDS = [
    (scheme.AccessToken, auth.create_access_token, auth.resolve_access_token),
    (scheme.RefreshToken, auth.create_refresh_token, auth.resolve_refresh_token),
]


def test_generate_token_fits_column() -> None:
    # Длина колонки String(64) зависит от этого значения.
    assert len(auth._generate_token()) == 64


def test_token_lifetimes(session: Session, add_user: Callable) -> None:
    add_user("frog")
    now = round(time.time() * 1000)

    access = auth.create_access_token(session, "frog")
    refresh = auth.create_refresh_token(session, "frog")

    access_expires = session.get(scheme.AccessToken, access).expires_at
    refresh_expires = session.get(scheme.RefreshToken, refresh).expires_at
    assert access_expires - now == pytest.approx(
        config.access_token_lifetime_ms, abs=5000
    )
    assert refresh_expires - now == pytest.approx(
        config.refresh_token_lifetime_ms, abs=5000
    )


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_resolve_valid_token(
    session: Session,
    add_user: Callable,
    model: type,
    create: Callable,
    resolve: Callable,
) -> None:
    add_user("frog")
    token = create(session, "frog")

    status, username = resolve(session, token)

    assert not status.is_error
    assert username == "frog"


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_expired_token_is_rejected(
    session: Session,
    add_user: Callable,
    model: type,
    create: Callable,
    resolve: Callable,
) -> None:
    add_user("frog")
    token = create(session, "frog")
    session.get(model, token).expires_at = round(time.time() * 1000) - 1
    session.flush()

    status, username = resolve(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None
    # Метод ответит ошибкой, и удаление на этом пути всё равно откатилось бы.
    assert session.query(model).count() == 1


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_delete_expired_tokens(
    session: Session,
    add_user: Callable,
    model: type,
    create: Callable,
    resolve: Callable,
) -> None:
    add_user("frog")
    add_user("toad")
    expired = create(session, "frog")
    active = create(session, "frog")
    foreign_expired = create(session, "toad")
    past = round(time.time() * 1000) - 1
    session.get(model, expired).expires_at = past
    session.get(model, foreign_expired).expires_at = past
    session.flush()

    auth.delete_expired_tokens(session, "frog")

    remaining = {row.token for row in session.query(model).all()}
    assert remaining == {active, foreign_expired}


@pytest.mark.parametrize("token", ["", "unknown"])
def test_resolve_missing_token(session: Session, token: str) -> None:
    status, username = auth.resolve_access_token(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None


def test_token_kinds_are_not_interchangeable(
    session: Session, add_user: Callable
) -> None:
    add_user("frog")
    access = auth.create_access_token(session, "frog")
    refresh = auth.create_refresh_token(session, "frog")

    for status, _ in (
        auth.resolve_refresh_token(session, access),
        auth.resolve_access_token(session, refresh),
    ):
        assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")


def test_revoke_token(session: Session, add_user: Callable) -> None:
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
    session: Session, add_user: Callable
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
    session: Session, add_user: Callable
) -> None:
    add_user("frog")

    access = auth.create_access_token(session, "FROG")
    refresh = auth.create_refresh_token(session, "FROG")

    assert session.get(scheme.AccessToken, access).username == "frog"
    assert session.get(scheme.RefreshToken, refresh).username == "frog"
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
    session.get(scheme.AccessToken, access).expires_at = 1
    session.flush()
    auth.delete_expired_tokens(session, "FROG")
    assert session.get(scheme.AccessToken, access) is None

    auth.revoke_all_tokens(session, "FROG")
    assert session.query(scheme.AccessToken).count() == 0
    assert session.query(scheme.RefreshToken).count() == 0


@pytest.mark.parametrize("model, create, resolve", TOKEN_KINDS)
def test_deleted_user_token_is_rejected(
    session: Session,
    add_user: Callable,
    model: type,
    create: Callable,
    resolve: Callable,
) -> None:
    add_user("frog")
    token = create(session, "frog")
    session.get(scheme.User, "frog").is_deleted = True
    session.flush()

    status, username = resolve(session, token)

    assert_error_status(status, ErrorType.InvalidToken, "Missing or invalid token")
    assert username is None


def test_get_refresh_token_owner(session: Session, add_user: Callable) -> None:
    add_user("frog")
    add_user("toad")
    frog_refresh = auth.create_refresh_token(session, "frog")
    toad_refresh = auth.create_refresh_token(session, "toad")
    toad_expired = auth.create_refresh_token(session, "toad")
    session.get(scheme.RefreshToken, toad_expired).expires_at = (
        round(time.time() * 1000) - 1
    )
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
