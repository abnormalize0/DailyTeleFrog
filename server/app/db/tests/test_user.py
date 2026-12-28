"""
Компактные unit-тесты `app/db/user.py` и `app/db/auth.py` на реальной MySQL:
PBKDF2 и timing-защита, `authenticate`/`check_password`, уникальность и cooldown
`nickname`, детерминированные гонки (`commit_rows`), связи пользователей/тегов,
рейтинг и хранение хешей токенов.
"""

from collections.abc import Callable
import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.conftest import CommitRows
from app.db import article, auth, comment, scheme, user
from app.request_status import ErrorType
from app.tests.helpers import assert_error_status, open_snapshot, user_row


def test_pbkdf2_hashing_verify_and_timing_protection(session: Session) -> None:
    hashed = user._hash_password("secret123")
    assert hashed.startswith("600000$")
    assert hashed != user._hash_password("secret123")
    assert user._verify_password("secret123", hashed)
    assert not user._verify_password("wrong", hashed)
    assert user._DUMMY_PASSWORD_HASH.startswith("600000$")

    assert not user.add_user(
        session, "Frog", "FrogNick", "secret123", "Frog@Test.Test", None, None
    ).is_error
    stored = session.get(scheme.User, "frog")
    assert stored is not None and stored.password != "secret123"

    # Проверка новых сигнатур authenticate -> str | None и check_password -> bool.
    assert user.authenticate(session, "secret123", username="FROG") == "frog"
    assert user.authenticate(session, "secret123", email="frog@test.test") == "frog"
    assert user.authenticate(session, "wrong", username="frog") is None
    assert user.authenticate(session, "secret123", username="nobody") is None
    assert user.check_password(session, "secret123", username="frog") is True
    assert user.check_password(session, "wrong", username="frog") is False

    # XOR-инвариант идентификаторов.
    for kwargs in (
        {"username": "frog", "email": "frog@test.test"},
        {"username": None, "email": None},
        {"username": "", "email": ""},
    ):
        with pytest.raises(ValueError, match="Specify exactly one"):
            user.authenticate(session, "secret123", **kwargs)
        with pytest.raises(ValueError, match="Specify exactly one"):
            user.check_password(session, "secret123", **kwargs)
        with pytest.raises(ValueError, match="Specify exactly one"):
            user.is_user_not_exist(session, **kwargs)

    # Мягкое удаление: authenticate и check_password отклоняют, но прогоняют PBKDF2.
    assert not user.delete(session, "frog").is_error
    t0 = time.perf_counter()
    assert user.authenticate(session, "secret123", username="frog") is None
    assert user.authenticate(session, "secret123", username="missing_user") is None
    assert user.check_password(session, "secret123", email="frog@test.test") is False
    assert (time.perf_counter() - t0) > 0.05


def test_user_crud_nickname_cooldown_relations_and_not_found(
    session: Session,
) -> None:
    assert not user.add_user(
        session, "alice", "alice_nick", "pass1234", "alice@test.test", None, None
    ).is_error
    assert not user.add_user(
        session, "bob", "bob_nick", "pass1234", "bob@test.test", None, None
    ).is_error

    # Регистрация с занятым username/email/nickname (без учёта регистра/диакритики).
    for uname, nick, mail, expected_msg in (
        ("ALICE", "u1", "u1@t.t", "User with username alice already exists"),
        (
            "u2",
            "u2",
            "ALICE@test.test",
            "User with email ALICE@test.test already exists",
        ),
        ("u3", "ALICE_NICK", "u3@t.t", "User with nickname ALICE_NICK already exists"),
    ):
        st = user.add_user(session, uname, nick, "pass1234", mail, None, None)
        assert_error_status(st, ErrorType.Conflict, expected_msg)

    # Смена ника, 7-дневный cooldown, смена регистра без cooldown, возврат к своему.
    assert not user.update_nickname(session, "alice", "Ёж").is_error
    st_cd = user.update_nickname(session, "alice", "OtherNick")
    assert_error_status(
        st_cd,
        ErrorType.TooManyRequests,
        "Nickname can only be changed once every 7 days",
    )
    assert st_cd.retry_after is not None and st_cd.retry_after >= 1

    # Регистр/диакритика текущего ника разрешены и не сбрасывают таймер.
    assert not user.update_nickname(session, "alice", "еж").is_error
    # Истекаем cooldown -> можно вернуться к прошлому нику, чужой прошлый занят.
    session.execute(
        text(
            "UPDATE users SET nickname_change_available_at = 1 "
            "WHERE username = 'alice'"
        )
    )
    session.flush()
    assert_error_status(
        user.update_nickname(session, "alice", "BOB_NICK"),
        ErrorType.Conflict,
        "User with nickname BOB_NICK already exists",
    )
    assert not user.update_nickname(session, "alice", "alice_nick").is_error
    assert_error_status(
        user.add_user(session, "carol", "ёж", "pass1234", "c@t.t", None, None),
        ErrorType.Conflict,
        "User with nickname ёж already exists",
    )

    # Обновление email (конфликт и успех).
    assert_error_status(
        user.update_email(session, "alice", "bob@test.test"),
        ErrorType.Conflict,
        "User with email bob@test.test already exists",
    )
    assert not user.update_email(session, "alice", "alice2@test.test").is_error

    # Связи пользователей и тегов (взаимоисключение, снятие, ошибки).
    assert_error_status(
        user.sub_user(session, "alice", "alice"),
        ErrorType.Forbidden,
        "User cannot subscribe to or block themselves",
    )
    assert_error_status(
        user.sub_user(session, "alice", "ghost"),
        ErrorType.NotFound,
        "Cannot find user with username: ghost",
    )
    assert not user.block_user(session, "alice", "bob").is_error
    assert not user.sub_user(session, "alice", "bob").is_error
    assert user.get_user_relations(session, "alice")[1] == (["bob"], [])
    assert not user.unblock_user(session, "alice", "bob").is_error
    assert user.get_sub_user(session, "alice")[1] == ["bob"]
    assert not user.unsub_user(session, "alice", "bob").is_error
    assert user.get_sub_user(session, "alice")[1] == []

    assert not user.block_tag(session, "alice", "RPG").is_error
    assert not user.sub_tag(session, "alice", "rpg").is_error
    assert user.get_tag_relations(session, "alice")[1] == (["RPG"], [])
    assert not user.unblock_tag(session, "alice", "rpg").is_error
    assert not user.unsub_tag(session, "alice", "rpg").is_error
    assert user.get_sub_tag(session, "alice")[1] == []

    # NotFound ветки для неизвестного пользователя (включая get_tag_relations).
    ghost_msg = "Cannot find user with username: ghost"
    for st in (
        user.delete(session, "ghost"),
        user.change_password(session, "pass1234", "ghost"),
        user.update_email(session, "ghost", "g@t.t"),
        user.update_nickname(session, "ghost", "x"),
        user.update_description(session, "ghost", "x"),
        user.update_avatar(session, "ghost", "https://example.com/a.png"),
        user.sub_user(session, "ghost", "bob"),
        user.block_user(session, "ghost", "bob"),
        user.unsub_user(session, "ghost", "bob"),
        user.unblock_user(session, "ghost", "bob"),
        user.sub_tag(session, "ghost", "rpg"),
        user.block_tag(session, "ghost", "rpg"),
        user.unsub_tag(session, "ghost", "rpg"),
        user.unblock_tag(session, "ghost", "rpg"),
        user.get_name_history(session, "ghost")[0],
        user.get_sub_user(session, "ghost")[0],
        user.get_blacklist_user(session, "ghost")[0],
        user.get_sub_tag(session, "ghost")[0],
        user.get_blacklist_tag(session, "ghost")[0],
        user.get_user_relations(session, "ghost")[0],
        user.get_tag_relations(session, "ghost")[0],
        user.get_rating(session, "ghost")[0],
        user.preview(session, "ghost")[0],
    ):
        assert_error_status(st, ErrorType.NotFound, ghost_msg)

    # Рейтинг исключает удалённые статьи и комментарии.
    aid = article.post(
        session,
        "T",
        [{"type": "text", "content": "b"}],
        "alice",
        {"text": "p", "image": ""},
    )
    assert not article.like(session, aid, "bob").is_error
    _, cid = comment.add(session, aid, -1, "c", "alice")
    assert cid is not None and not comment.like(session, cid, "bob").is_error
    assert user.get_rating(session, "alice")[1] == 2
    assert not comment.delete(session, cid, "alice").is_error
    assert user.get_rating(session, "alice")[1] == 1
    assert not article.delete(session, aid, "alice").is_error
    assert user.get_rating(session, "alice")[1] == 0

    # Удаление пользователя чистит входящие связи и скрывает его из подписок.
    assert not user.sub_user(session, "bob", "alice").is_error
    assert not user.delete(session, "alice").is_error
    assert user.get_sub_user(session, "bob")[1] == []
    assert_error_status(
        user.sub_user(session, "bob", "alice"),
        ErrorType.NotFound,
        "Cannot find user with username: alice",
    )


def test_user_commit_rows_races_and_integrity_errors(
    session: Session, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("alice"), user_row("bob"))

    # Гонка add_user по username, email и nickname.
    for uname, nick, mail, msg in (
        ("racer", "uniq1", "u1@t.t", "User with username racer already exists"),
        (
            "uniq2",
            "uniq2",
            "racer@test.test",
            "User with email racer@test.test already exists",
        ),
        (
            "uniq3",
            "racer_nick",
            "u3@t.t",
            "User with nickname racer_nick already exists",
        ),
    ):
        session.rollback()
        open_snapshot(session)
        if uname == "racer":
            commit_rows(
                user_row("racer"),
                scheme.UserNickname(nickname="racer_nick", username="racer"),
            )
        st = user.add_user(session, uname, nick, "pass1234", mail, None, None)
        assert_error_status(st, ErrorType.Conflict, msg)
    session.rollback()

    # Гонка update_email и update_nickname.
    open_snapshot(session)
    commit_rows(
        user_row("taken_mail"),
        scheme.UserNickname(nickname="taken_mail_nick", username="taken_mail"),
    )
    assert_error_status(
        user.update_email(session, "alice", "taken_mail@test.test"),
        ErrorType.Conflict,
        "User with email taken_mail@test.test already exists",
    )
    session.rollback()
    assert_error_status(
        user.update_nickname(session, "alice", "taken_mail_nick"),
        ErrorType.Conflict,
        "User with nickname taken_mail_nick already exists",
    )
    session.rollback()

    # Гонка sub vs block пользователя и тега оставляет ровно одну строку.
    open_snapshot(session)
    commit_rows(
        scheme.UserRelation(
            username="alice", target_username="bob", relation_type="blacklist"
        ),
        scheme.TagRelation(username="alice", tag_name="rpg", relation_type="blacklist"),
    )
    assert not user.sub_user(session, "alice", "bob").is_error
    assert not user.sub_tag(session, "alice", "rpg").is_error
    assert user.get_user_relations(session, "alice")[1] == (["bob"], [])
    assert user.get_tag_relations(session, "alice")[1] == (["rpg"], [])

    # Нераспознанный 1062-ключ и не-1062 IntegrityError пробрасываются (fail-loud).
    session.execute(
        text(
            "CREATE TRIGGER fail_dup_unknown BEFORE INSERT ON users FOR EACH ROW "
            "SIGNAL SQLSTATE '23000' SET MYSQL_ERRNO = 1062, "
            "MESSAGE_TEXT = \"Duplicate entry 'x' for key 'users.mystery_key'\""
        )
    )
    with pytest.raises(IntegrityError):
        user.add_user(session, "z1", "z1", "pass1234", "z1@t.t", None, None)
    session.rollback()

    # Не-1062 IntegrityError (код 1048 NOT NULL) также пробрасывается наверх.
    session.execute(
        text(
            "CREATE TRIGGER fail_non_dup BEFORE INSERT ON users FOR EACH ROW "
            "SIGNAL SQLSTATE '23000' SET MYSQL_ERRNO = 1048, "
            "MESSAGE_TEXT = 'Column cannot be null'"
        )
    )
    with pytest.raises(IntegrityError):
        user.add_user(session, "z2", "z2", "pass1234", "z2@t.t", None, None)
    session.rollback()


def test_auth_tokens_hashing_expiry_and_revocation(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("alice")
    raw_access = auth.create_access_token(session, "alice")
    raw_refresh = auth.create_refresh_token(session, "alice")
    assert len(raw_access) == 64 and len(raw_refresh) == 64

    # В БД хранится только SHA-256 хеш, не сырой токен.
    assert session.get(scheme.AccessToken, raw_access) is None
    assert session.get(scheme.AccessToken, auth.hash_token(raw_access)) is not None
    assert auth.resolve_access_token(session, raw_access)[1] == "alice"
    assert auth.resolve_refresh_token(session, raw_refresh)[1] == "alice"
    assert auth.resolve_access_token(session, raw_refresh)[1] is None
    assert auth.resolve_refresh_token(session, raw_access)[1] is None
    assert auth.get_refresh_token_owner(session, raw_refresh) == "alice"
    assert auth.get_refresh_token_owner(session, "missing_token") is None

    # Истёкший токен не резолвится и удаляется delete_expired_tokens.
    exp_acc = "expired_access_raw"
    exp_ref = "expired_refresh_raw"
    session.add_all(
        [
            scheme.AccessToken(
                token=auth.hash_token(exp_acc), username="alice", expires_at=1
            ),
            scheme.RefreshToken(
                token=auth.hash_token(exp_ref), username="alice", expires_at=1
            ),
        ]
    )
    session.flush()
    assert auth.resolve_access_token(session, exp_acc)[1] is None
    assert auth.resolve_refresh_token(session, exp_ref)[1] is None
    assert auth.get_refresh_token_owner(session, exp_ref) == "alice"

    auth.delete_expired_tokens(session, "alice")
    assert auth.get_refresh_token_owner(session, exp_ref) is None
    assert auth.resolve_access_token(session, raw_access)[1] == "alice"

    auth.revoke_all_tokens(session, "alice")
    assert auth.resolve_access_token(session, raw_access)[1] is None
    assert auth.resolve_refresh_token(session, raw_refresh)[1] is None
