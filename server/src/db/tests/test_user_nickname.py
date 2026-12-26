"""
Unit-тесты уникальности, вечного закрепления и ограничения частоты смены `nickname`
на настоящей MySQL (`REQ-USR-001`, `REQ-USR-002`, `REQ-USR-003`, `REQ-USR-006`,
`REQ-USR-012`, `AC-01`..`AC-05`, `AC-07`).
"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from src import config
from src.conftest import CommitRows
from src.db import rows, scheme, user
from src.db.scheme.base import NICKNAME_MAX_LENGTH
from src.request_status import ErrorType
from src.tests.helpers import assert_error_status, open_snapshot, user_row


def test_scheme_enforces_unique_nickname_and_reservations_in_mysql(
    session: Session,
) -> None:
    """REQ-USR-012 / REQ-SYS-009 / AC-01: уникальность `users.nickname` и
    первичный ключ `user_nicknames.nickname` отклоняют коллизии по регистру и
    диакритике (`utf8mb4_0900_ai_ci`) на уровне самой MySQL.
    """
    session.add(
        scheme.User(
            username="u1",
            email="u1@test.test",
            nickname="Frog",
            password="hash",
            creation_date=1000,
        )
    )
    session.add(
        scheme.User(
            username="u2",
            email="u2@test.test",
            nickname="ёж",
            password="hash",
            creation_date=1000,
        )
    )
    session.flush()

    for idx, dup_nick in enumerate(("frog", "FROG", "еж", "ЁЖ")):
        with pytest.raises(IntegrityError) as exc_info, session.begin_nested():
            session.add(
                scheme.User(
                    username=f"dup_{idx}",
                    email=f"dup_{idx}@test.test",
                    nickname=dup_nick,
                    password="hash",
                    creation_date=1000,
                )
            )
            session.flush()
        assert rows.extract_duplicate_key_name(exc_info.value) == (
            "users.uq_users_nickname"
        )

    session.add(scheme.UserNickname(nickname="Frog", username="u1"))
    session.add(scheme.UserNickname(nickname="ёж", username="u2"))
    session.flush()

    for dup_nick in ("frog", "еж"):
        with pytest.raises(IntegrityError) as exc_info, session.begin_nested():
            session.add(scheme.UserNickname(nickname=dup_nick, username="u2"))
            session.flush()
        assert rows.extract_duplicate_key_name(exc_info.value) == (
            "user_nicknames.PRIMARY"
        )

    # Проверка предела длины NICKNAME_MAX_LENGTH на user_nicknames.
    max_nick = "n" * NICKNAME_MAX_LENGTH
    session.add(scheme.UserNickname(nickname=max_nick, username="u1"))
    session.flush()
    with pytest.raises(DataError), session.begin_nested():
        session.add(
            scheme.UserNickname(nickname="n" * (NICKNAME_MAX_LENGTH + 1), username="u1")
        )
        session.flush()


def test_extract_duplicate_key_name_handles_adversarial_values() -> None:
    """REQ-USR-001 / AC-07: парсер имени ключа 1062 якорится в конце строки,
    поэтому ник, содержащий подстроку `for key '`, не подменяет реальный ключ.
    """
    adversarial = IntegrityError(
        "INSERT ...",
        {},
        Exception(
            1062,
            "Duplicate entry 'evil for key 'users.PRIMARY'' "
            "for key 'users.uq_users_nickname'",
        ),
    )
    assert rows.extract_duplicate_key_name(adversarial) == "users.uq_users_nickname"

    unrecognized = IntegrityError("INSERT ...", {}, Exception(1062, "weird format"))
    assert rows.extract_duplicate_key_name(unrecognized) is None

    fk_error = IntegrityError(
        "INSERT ...", {}, Exception(1452, "Cannot add for key 'users.PRIMARY'")
    )
    assert rows.extract_duplicate_key_name(fk_error) is None


def test_add_user_rejects_duplicate_nickname_case_and_diacritics(
    session: Session,
) -> None:
    """REQ-USR-001 / AC-02: регистрация с уже занятым `nickname` (в т.ч. в другом
    регистре или диакритике по `utf8mb4_0900_ai_ci`) отклоняется с 409 Conflict.
    """
    assert not user.add_user(
        session, "alice", "Ёж", "password123", "alice@test.test"
    ).is_error

    for taken_nick in ("Ёж", "ёж", "Еж", "еж"):
        status = user.add_user(
            session, "bob", taken_nick, "password123", "bob@test.test"
        )
        assert_error_status(
            status,
            ErrorType.Conflict,
            f"User with nickname {taken_nick} already exists",
        )

    # Порядок проверок при множественном конфликте: username -> email -> nickname.
    both_user_and_nick = user.add_user(
        session, "alice", "Ёж", "password123", "other@test.test"
    )
    assert_error_status(
        both_user_and_nick,
        ErrorType.Conflict,
        "User with username alice already exists",
    )
    both_email_and_nick = user.add_user(
        session, "other", "Ёж", "password123", "alice@test.test"
    )
    assert_error_status(
        both_email_and_nick,
        ErrorType.Conflict,
        "User with email alice@test.test already exists",
    )


def test_add_user_lost_race_nickname_and_past_nickname(
    session: Session, commit_rows: CommitRows
) -> None:
    """REQ-USR-001 / AC-07: проигранная гонка регистрации по `nickname` (и по
    текущему, и по прошлому нику в `user_nicknames`) возвращает точный 409 по
    `nickname`.
    """
    # Гонка по текущему nickname (срабатывает users.uq_users_nickname).
    open_snapshot(session)
    commit_rows(
        user_row("alice"),
        scheme.UserNickname(nickname="alice_nickname", username="alice"),
    )
    status = user.add_user(
        session, "bob", "ALICE_NICKNAME", "password123", "bob@test.test"
    )
    assert_error_status(
        status,
        ErrorType.Conflict,
        "User with nickname ALICE_NICKNAME already exists",
    )
    session.rollback()

    # Гонка по прошлому nickname (в users.nickname его нет, срабатывает
    # user_nicknames.PRIMARY).
    open_snapshot(session)
    commit_rows(scheme.UserNickname(nickname="PastNick", username="alice"))
    status_past = user.add_user(
        session, "charlie", "pastnick", "password123", "charlie@test.test"
    )
    assert_error_status(
        status_past,
        ErrorType.Conflict,
        "User with nickname pastnick already exists",
    )


def test_add_user_unrecognized_1062_key_fails_loud(session: Session) -> None:
    """REQ-USR-001 / AC-07: нераспознанное имя ключа 1062 не маскируется тихим
    фолбэком под 409, а пробрасывается как IntegrityError (500).
    """
    # Создаём временный нестандартный UNIQUE-индекс на description в этой сессии
    # и провоцируем 1062 по незнакомому имени ключа.
    session.execute(
        text("ALTER TABLE users ADD UNIQUE INDEX uq_unexpected_desc (description(32))")
    )
    try:
        assert not user.add_user(
            session,
            "first_u",
            "FirstNick",
            "password123",
            "first@test.test",
            description="same_desc",
        ).is_error
        with pytest.raises(IntegrityError):
            user.add_user(
                session,
                "second_u",
                "SecondNick",
                "password123",
                "second@test.test",
                description="same_desc",
            )
    finally:
        session.rollback()
        session.execute(text("ALTER TABLE users DROP INDEX uq_unexpected_desc"))


def test_update_nickname_rejects_other_users_current_and_past_nickname(
    session: Session,
) -> None:
    """REQ-USR-003 / REQ-USR-012 / AC-03: нельзя занять ни текущий, ни прошлый
    `nickname` другого пользователя (в т.ч. в другом регистре/диакритике).
    """
    assert not user.add_user(
        session, "alice", "OldFrog", "password123", "alice@test.test"
    ).is_error
    assert not user.add_user(
        session, "bob", "BobNick", "password123", "bob@test.test"
    ).is_error
    # Первая смена alice доступна сразу: OldFrog остаётся закреплён за alice.
    assert not user.update_nickname(session, "alice", "NewFrog").is_error

    for taken_nick in ("NewFrog", "newfrog", "OldFrog", "oldfrog"):
        status = user.update_nickname(session, "bob", taken_nick)
        assert_error_status(
            status,
            ErrorType.Conflict,
            f"User with nickname {taken_nick} already exists",
        )


def test_update_nickname_cooldown_case_diacritics_and_return(
    session: Session,
) -> None:
    """REQ-USR-002 / REQ-USR-003 / REQ-USR-012 / AC-04 / AC-05: полный жизненный
    цикл 7-дневного таймера, правка регистра/диакритики, возврат к своему
    прошлому нику и значение `nickname_change_available_at`.
    """
    assert not user.add_user(
        session, "alice", "Еж", "password123", "alice@test.test"
    ).is_error
    assert not user.add_user(
        session, "bob", "BobNick", "password123", "bob@test.test"
    ).is_error

    # До первой смены таймер не активен.
    _, initial_fields = user.get_scalar_fields(
        session, "alice", ["nickname_change_available_at"]
    )
    assert initial_fields == {"nickname_change_available_at": None}

    # Повтор и правка регистра/диакритики при неактивном таймере не запускают его.
    assert not user.update_nickname(session, "alice", "Еж").is_error
    assert not user.update_nickname(session, "alice", "Ёж").is_error
    _, after_case_fields = user.get_scalar_fields(
        session, "alice", ["nickname", "nickname_change_available_at"]
    )
    assert after_case_fields == {"nickname": "Ёж", "nickname_change_available_at": None}

    # Первая смена на другой ник доступна сразу и выставляет таймер на ~7 дней.
    before_ms = round(time.time() * 1000)
    assert not user.update_nickname(session, "alice", "Frog").is_error
    after_ms = round(time.time() * 1000)

    _, active_fields = user.get_scalar_fields(
        session, "alice", ["nickname", "nickname_change_available_at"]
    )
    assert active_fields is not None
    available_at = active_fields["nickname_change_available_at"]
    assert isinstance(available_at, int)
    assert (
        before_ms + config.nickname_change_cooldown_ms
        <= available_at
        <= after_ms + config.nickname_change_cooldown_ms
    )

    # Во время таймера: новый ник, возврат к своему прошлому ("Еж") и чужой ник
    # ("BobNick", приоритет 429 > 409) отклоняются с 429 и retry_after >= 1.
    for blocked_nick in ("BrandNew", "Еж", "BobNick"):
        too_early = user.update_nickname(session, "alice", blocked_nick)
        assert_error_status(
            too_early,
            ErrorType.TooManyRequests,
            "Nickname can only be changed once every 7 days",
        )
        assert too_early.retry_after is not None and too_early.retry_after >= 1

    # Повтор и смена регистра текущего ника во время таймера проходят и не сдвигают его.
    assert not user.update_nickname(session, "alice", "Frog").is_error
    assert not user.update_nickname(session, "alice", "frog").is_error
    _, still_active = user.get_scalar_fields(
        session, "alice", ["nickname", "nickname_change_available_at"]
    )
    assert still_active == {
        "nickname": "frog",
        "nickname_change_available_at": available_at,
    }

    # Имитируем истечение 7 дней: get_scalar_fields нормализует истёкший таймер в None.
    alice_row = session.get(scheme.User, "alice")
    assert alice_row is not None
    alice_row.nickname_change_available_at = round(time.time() * 1000) - 1
    session.flush()
    _, expired_fields = user.get_scalar_fields(
        session, "alice", ["nickname_change_available_at"]
    )
    assert expired_fields == {"nickname_change_available_at": None}

    # После истечения 7 дней возврат к своему прошлому нику (в т.ч. в другом регистре)
    # разрешён и запускает новый 7-дневный таймер.
    assert not user.update_nickname(session, "alice", "ёж").is_error
    _, renewed_fields = user.get_scalar_fields(
        session, "alice", ["nickname", "nickname_change_available_at"]
    )
    assert renewed_fields is not None
    assert renewed_fields["nickname"] == "ёж"
    renewed_at = renewed_fields["nickname_change_available_at"]
    assert isinstance(renewed_at, int) and renewed_at > round(time.time() * 1000)


def test_update_nickname_lost_race(session: Session, commit_rows: CommitRows) -> None:
    """REQ-USR-012 / AC-07: проигранная гонка смены ника возвращает 409 Conflict."""
    commit_rows(
        user_row("alice"),
        scheme.UserNickname(nickname="alice_nickname", username="alice"),
    )
    open_snapshot(session)
    commit_rows(
        user_row("bob"),
        scheme.UserNickname(nickname="bob_nickname", username="bob"),
    )

    status = user.update_nickname(session, "alice", "BOB_NICKNAME")
    assert_error_status(
        status,
        ErrorType.Conflict,
        "User with nickname BOB_NICKNAME already exists",
    )


def test_deleted_user_keeps_current_and_past_nicknames_reserved(
    session: Session,
) -> None:
    """REQ-USR-006 / AC-02 / AC-03: после мягкого удаления аккаунта и его текущий,
    и его прошлые `nickname` остаются навсегда занятыми.
    """
    assert not user.add_user(
        session, "alice", "OldAlice", "password123", "alice@test.test"
    ).is_error
    assert not user.add_user(
        session, "bob", "BobNick", "password123", "bob@test.test"
    ).is_error
    assert not user.update_nickname(session, "alice", "CurrentAlice").is_error
    assert not user.delete(session, "alice").is_error

    for taken_nick in ("CurrentAlice", "currentalice", "OldAlice", "oldalice"):
        reg_status = user.add_user(
            session, "charlie", taken_nick, "password123", "charlie@test.test"
        )
        assert_error_status(
            reg_status,
            ErrorType.Conflict,
            f"User with nickname {taken_nick} already exists",
        )
        patch_status = user.update_nickname(session, "bob", taken_nick)
        assert_error_status(
            patch_status,
            ErrorType.Conflict,
            f"User with nickname {taken_nick} already exists",
        )
