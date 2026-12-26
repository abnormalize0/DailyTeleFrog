"""
Этот файл служит для хранения unit-тестов src/db/user.py: хеширования паролей (без
БД), а также регистрации, мягкого удаления, подписок и рейтинга на настоящей MySQL.
"""

import hashlib
import time
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager

import pytest
from sqlalchemy import Engine
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.conftest import CommitRows
from src.db import article, comment, scheme, user
from src.db.scheme.base import RelationType
from src.request_status import ErrorType, Status
from src.tests.helpers import assert_error_status, open_snapshot, user_row


def test_hash_password_format() -> None:
    iterations, salt, digest = user._hash_password("password").split("$")

    assert int(iterations) == user._PASSWORD_HASH_ITERATIONS
    assert len(salt) == user._PASSWORD_SALT_BYTES * 2
    # 32 байта SHA-256 в hex.
    assert len(digest) == 64


def test_dummy_password_hash_format() -> None:
    iterations, salt, digest = user._DUMMY_PASSWORD_HASH.split("$")

    assert int(iterations) == user._PASSWORD_HASH_ITERATIONS
    assert len(salt) == user._PASSWORD_SALT_BYTES * 2
    assert len(digest) == hashlib.new(user._PBKDF2_HASH_NAME).digest_size * 2
    bytes.fromhex(salt)
    bytes.fromhex(digest)


def test_hash_password_is_salted() -> None:
    assert user._hash_password("password") != user._hash_password("password")


def test_verify_password() -> None:
    stored = user._hash_password("пароль")

    assert user._verify_password("пароль", stored)
    assert not user._verify_password("другой", stored)


def test_verify_password_uses_stored_iterations() -> None:
    # Рост числа итераций в коде не должен ломать вход со старыми хешами.
    salt = b"salt"
    digest = hashlib.pbkdf2_hmac("sha256", b"password", salt, 1000)

    assert user._verify_password("password", f"1000${salt.hex()}${digest.hex()}")


def test_add_user_stores_only_hash(session: Session) -> None:
    status = user.add_user(session, "frog", "Frog", "password", "frog@test.test")

    assert not status.is_error
    created = session.get(scheme.User, "frog")
    assert created is not None
    assert "password" not in created.password
    assert isinstance(created.creation_date, int)
    assert created.creation_date > 0


def test_check_password(session: Session) -> None:
    user.add_user(session, "frog", "Frog", "password", "frog@test.test")

    assert user.check_password(session, "password", username="frog")[1]
    assert user.check_password(session, "password", email="frog@test.test")[1]
    assert not user.check_password(session, "wrong", username="frog")[1]
    assert not user.check_password(session, "password", username="nobody")[1]


def test_add_user_conflicts_ignore_case(
    session: Session, add_user: Callable[[str], str]
) -> None:
    # Без учёта регистра строки сравнивает MySQL (см. scheme/base.py), и такое
    # поведение нельзя проверить без настоящей базы.
    add_user("frog")

    same_username = user.add_user(session, "FROG", "n", "p", "other@test.test")
    same_email = user.add_user(session, "other", "n", "p", "FROG@test.test")

    assert_error_status(
        same_username, ErrorType.Conflict, "User with username frog already exists"
    )
    assert_error_status(
        same_email, ErrorType.Conflict, "User with email FROG@test.test already exists"
    )


def test_delete_is_soft_and_keeps_names_taken(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    assert not user.delete(session, "frog").is_error

    assert user.is_user_not_exist(session, username="frog")
    frog_row = session.get(scheme.User, "frog")
    assert frog_row is not None
    assert frog_row.is_deleted
    assert_error_status(
        user.add_user(session, "frog", "n", "p", "new@test.test"),
        ErrorType.Conflict,
        "User with username frog already exists",
    )
    assert_error_status(
        user.delete(session, "frog"),
        ErrorType.NotFound,
        "Cannot find user with username: frog",
    )


@pytest.mark.parametrize(
    "username, email, expected_detail",
    [
        ("frog", "other@test.test", "User with username frog already exists"),
        ("other", "frog@test.test", "User with email frog@test.test already exists"),
    ],
)
def test_add_user_lost_race(
    session: Session,
    commit_rows: CommitRows,
    username: str,
    email: str,
    expected_detail: str,
) -> None:
    open_snapshot(session)
    commit_rows(user_row("frog"))

    status = user.add_user(session, username, "n", "p", email)

    assert_error_status(status, ErrorType.Conflict, expected_detail)


def test_update_email_lost_race(session: Session, commit_rows: CommitRows) -> None:
    commit_rows(user_row("frog"))
    open_snapshot(session)
    commit_rows(user_row("toad"))

    status = user.update_email(session, "frog", "toad@test.test")

    assert_error_status(
        status, ErrorType.Conflict, "User with email toad@test.test already exists"
    )


def test_delete_removes_relations_to_user(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("follower")
    add_user("blocker")
    user.sub_user(session, "follower", "frog")
    user.block_user(session, "blocker", "frog")
    user.sub_user(session, "frog", "follower")

    user.delete(session, "frog")

    relations = session.query(scheme.UserRelation).all()
    # Подписки самого удалённого аккаунта остаются: они ни на кого не влияют,
    # а входящие подписки и блокировки других пользователей на него удаляются.
    assert [
        (row.username, row.target_username, row.relation_type) for row in relations
    ] == [("frog", "follower", RelationType.SUBSCRIPTION.value)]


def test_update_nickname_history(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    # Смена, повтор того же значения, возврат к старому (после истечения 7 дней)
    # и вторая смена: возврат упал бы на первичном ключе истории без проверки на
    # существующую запись.
    frog = session.get(scheme.User, "frog")
    assert frog is not None
    for nickname in ["second", "second", "frog_nickname", "second"]:
        if nickname != "second" or frog.nickname != "second":
            frog.nickname_change_available_at = None
            session.flush()
        assert not user.update_nickname(session, "frog", nickname).is_error

    _, history = user.get_name_history(session, "frog")
    assert history is not None
    assert sorted(history) == ["frog_nickname", "second"]


def test_sub_user_replaces_block(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    user.block_user(session, "frog", "toad")

    assert not user.sub_user(session, "frog", "toad").is_error
    # Повтор идемпотентен: PATCH описывает состояние, которое уже достигнуто.
    assert not user.sub_user(session, "frog", "toad").is_error

    relations = session.query(scheme.UserRelation).all()
    assert len(relations) == 1
    assert relations[0].relation_type == RelationType.SUBSCRIPTION.value


def test_user_relations_errors(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    for action in (user.sub_user, user.block_user):
        assert_error_status(
            action(session, "nobody", "frog"),
            ErrorType.NotFound,
            "Cannot find user with username: nobody",
        )
        assert_error_status(
            action(session, "frog", "frog"),
            ErrorType.Forbidden,
            "User cannot subscribe to or block themselves",
        )
        for target in ("nobody", ""):
            assert_error_status(
                action(session, "frog", target),
                ErrorType.NotFound,
                f"Cannot find user with username: {target}",
            )


def test_remove_user_relations(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    add_user("deleted_user")
    user.delete(session, "deleted_user")

    # Снятие подписки возвращает нейтральное состояние и идемпотентно.
    assert not user.sub_user(session, "frog", "toad").is_error
    assert not user.unsub_user(session, "FROG", "TOAD").is_error
    assert not user.unsub_user(session, "frog", "toad").is_error
    assert user.get_sub_user(session, "frog")[1] == []
    assert user.get_blacklist_user(session, "frog")[1] == []

    # Снятие блокировки не затрагивает активную подписку, и наоборот.
    assert not user.sub_user(session, "frog", "toad").is_error
    assert not user.unblock_user(session, "frog", "toad").is_error
    assert user.get_sub_user(session, "frog")[1] == ["toad"]

    assert not user.block_user(session, "frog", "toad").is_error
    assert not user.unsub_user(session, "frog", "toad").is_error
    assert user.get_blacklist_user(session, "frog")[1] == ["toad"]

    assert not user.unblock_user(session, "frog", "toad").is_error
    assert not user.unblock_user(session, "frog", "toad").is_error
    assert user.get_blacklist_user(session, "frog")[1] == []

    # Вызов снятия на самого себя идемпотентно успешен.
    assert not user.unsub_user(session, "frog", "frog").is_error
    assert not user.unblock_user(session, "frog", "frog").is_error

    # Несуществующий инициатор, несуществующая или удалённая цель дают NotFound.
    for action in (user.unsub_user, user.unblock_user):
        assert_error_status(
            action(session, "nobody", "frog"),
            ErrorType.NotFound,
            "Cannot find user with username: nobody",
        )
        for target in ("nobody", "deleted_user", ""):
            assert_error_status(
                action(session, "frog", target),
                ErrorType.NotFound,
                f"Cannot find user with username: {target}",
            )


def test_remove_tag_relations(session: Session, add_user: Callable[[str], str]) -> None:
    add_user("frog")

    # Снятие подписки на тег регистронезависимо (collation MySQL) и идемпотентно.
    assert not user.sub_tag(session, "frog", "C/C++").is_error
    assert not user.unsub_tag(session, "FROG", "c/c++").is_error
    assert not user.unsub_tag(session, "frog", "C/C++").is_error
    assert user.get_sub_tag(session, "frog")[1] == []

    # Снятие блокировки не затрагивает активную подписку, и наоборот.
    assert not user.sub_tag(session, "frog", "games").is_error
    assert not user.unblock_tag(session, "frog", "games").is_error
    assert user.get_sub_tag(session, "frog")[1] == ["games"]

    assert not user.block_tag(session, "frog", "games").is_error
    assert not user.unsub_tag(session, "frog", "games").is_error
    assert user.get_blacklist_tag(session, "frog")[1] == ["games"]

    assert not user.unblock_tag(session, "frog", "GAMES").is_error
    assert not user.unblock_tag(session, "frog", "games").is_error
    assert user.get_blacklist_tag(session, "frog")[1] == []

    for action in (user.unsub_tag, user.unblock_tag):
        assert_error_status(
            action(session, "nobody", "games"),
            ErrorType.NotFound,
            "Cannot find user with username: nobody",
        )


def test_get_rating_skips_deleted_content(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("fan")
    add_user("hater")
    kept = article.post(
        session,
        "kept",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    deleted = article.post(
        session,
        "deleted",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    _, kept_comment = comment.add(session, kept, -1, "text", "author")
    _, deleted_comment = comment.add(session, kept, -1, "text", "author")
    assert kept_comment is not None
    assert deleted_comment is not None

    article.like(session, kept, "fan")
    article.dislike(session, kept, "hater")
    comment.like(session, kept_comment, "fan")
    comment.dislike(session, kept_comment, "hater")
    # Реакции на удалённое обе положительные: разные знаки взаимно погасились бы,
    # и тест не заметил бы, что удалённое попало в подсчёт.
    article.like(session, deleted, "fan")
    comment.like(session, deleted_comment, "fan")
    article.delete(session, deleted, "author")
    comment.delete(session, deleted_comment, "author")

    assert user.get_rating(session, "author")[1] == 0


def test_cannot_subscribe_to_deleted_user(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")
    user.delete(session, "toad")

    status = user.sub_user(session, "frog", "toad")
    assert_error_status(
        status,
        ErrorType.NotFound,
        "Cannot find user with username: toad",
    )


def test_update_email_conflict_keeps_old_value(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")

    assert_error_status(
        user.update_email(session, "frog", "TOAD@test.test"),
        ErrorType.Conflict,
        "User with email TOAD@test.test already exists",
    )
    assert user.get_scalar_fields(session, "frog", ["email"])[1] == {
        "email": "frog@test.test"
    }
    # Свой email не конфликт: повторный PUT /users/me/email не должен падать.
    assert not user.update_email(session, "frog", "frog@test.test").is_error


@pytest.mark.parametrize(
    "call",
    [
        lambda session: user.change_password(session, "new", "nobody"),
        lambda session: user.update_email(session, "nobody", "e@test.test"),
        lambda session: user.update_nickname(session, "nobody", "nickname"),
        lambda session: user.update_description(session, "nobody", "text"),
        lambda session: user.update_avatar(session, "nobody", "url"),
        lambda session: user.sub_tag(session, "nobody", "tag"),
        lambda session: user.block_tag(session, "nobody", "tag"),
    ],
)
def test_changes_of_unknown_user(
    session: Session, call: Callable[[Session], Status]
) -> None:
    assert_error_status(
        call(session), ErrorType.NotFound, "Cannot find user with username: nobody"
    )


@pytest.mark.parametrize(
    "getter",
    [
        user.get_rating,
        lambda session, username: user.get_scalar_fields(
            session,
            username,
            ["email", "nickname", "description", "avatar", "creation_date"],
        ),
        user.get_name_history,
        user.get_sub_user,
        user.get_blacklist_user,
        user.get_sub_tag,
        user.get_blacklist_tag,
        user.preview,
    ],
)
def test_reads_of_unknown_user(
    session: Session, getter: Callable[[Session, str], tuple[Status, object]]
) -> None:
    status, value = getter(session, "nobody")

    assert_error_status(
        status, ErrorType.NotFound, "Cannot find user with username: nobody"
    )
    assert value is None


def test_username_is_normalized_to_lowercase(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("toad")
    status = user.add_user(session, "Frog", "Frog", "password", "frog@test.test")
    assert not status.is_error
    created = session.query(scheme.User).where(scheme.User.username == "frog").one()
    assert created.username == "frog"

    # Обновление своего email при передаче username в верхнем регистре не конфликтует.
    assert not user.update_email(session, "FROG", "frog@test.test").is_error

    # Подписка на себя и блокировка себя в любом регистре отклоняются с Forbidden.
    for action in (user.sub_user, user.block_user):
        for caller, target in (("frog", "FROG"), ("FROG", "frog")):
            assert_error_status(
                action(session, caller, target),
                ErrorType.Forbidden,
                "User cannot subscribe to or block themselves",
            )

    # Чужие username в подписках и блокировках сохраняются в нижнем регистре.
    assert not user.sub_user(session, "FROG", "TOAD").is_error
    assert user.get_sub_user(session, "frog")[1] == ["toad"]
    assert not user.block_user(session, "FROG", "TOAD").is_error
    assert user.get_blacklist_user(session, "frog")[1] == ["toad"]


@pytest.mark.parametrize(
    "username, email",
    [
        ("frog", "frog@test.test"),
        ("frog", "toad@test.test"),
        (None, None),
        ("", ""),
        ("", None),
        (None, ""),
    ],
)
def test_is_user_not_exist_requires_single_identifier(
    session: Session,
    add_user: Callable[[str], str],
    username: str | None,
    email: str | None,
) -> None:
    add_user("frog")
    add_user("toad")

    with pytest.raises(ValueError, match="Specify exactly one of username or email"):
        user.is_user_not_exist(session, username=username, email=email)


@pytest.mark.parametrize(
    "username, email",
    [
        ("frog", "frog@test.test"),
        ("frog", "toad@test.test"),
        (None, None),
        ("", ""),
        ("", None),
        (None, ""),
    ],
)
def test_check_password_requires_single_identifier(
    session: Session, username: str | None, email: str | None
) -> None:
    user.add_user(session, "frog", "Frog", "frog_pass", "frog@test.test")
    user.add_user(session, "toad", "Toad", "toad_pass", "toad@test.test")

    with pytest.raises(ValueError, match="Specify exactly one of username or email"):
        user.check_password(session, "toad_pass", username=username, email=email)


def test_user_lookup_accepts_empty_other_identifier(session: Session) -> None:
    user.add_user(session, "frog", "Frog", "password", "frog@test.test")
    user.add_user(session, "deleted", "Deleted", "password", "deleted@test.test")
    user.delete(session, "deleted")

    assert not user.is_user_not_exist(session, username="frog", email="")
    assert not user.is_user_not_exist(session, username="", email="frog@test.test")
    assert user.is_user_not_exist(session, username="nobody", email="")
    assert user.is_user_not_exist(session, username="", email="nobody@test.test")
    assert user.is_user_not_exist(session, email="deleted@test.test")

    for kwargs in (
        {"username": "frog", "email": ""},
        {"username": "", "email": "frog@test.test"},
    ):
        status, ok = user.check_password(session, "password", **kwargs)
        assert not status.is_error
        assert ok

    status, ok = user.check_password(
        session, "wrong", username="", email="frog@test.test"
    )
    assert not status.is_error
    assert not ok

    status, ok = user.check_password(
        session, "password", username="", email="nobody@test.test"
    )
    assert not status.is_error
    assert not ok


def test_authenticate(session: Session) -> None:
    user.add_user(session, "frog", "Frog", "password", "frog@test.test")
    user.add_user(session, "deleted", "Deleted", "password", "deleted@test.test")
    user.delete(session, "deleted")

    assert user.authenticate(session, "password", username="FROG")[1] == "frog"
    assert user.authenticate(session, "password", email="FROG@test.test")[1] == "frog"
    assert user.authenticate(session, "wrong", username="frog")[1] is None
    assert user.authenticate(session, "password", username="nobody")[1] is None
    assert user.authenticate(session, "password", username="deleted")[1] is None
    assert user.authenticate(session, "password", email="deleted@test.test")[1] is None

    for username, email in (("frog", "frog@test.test"), (None, None), ("", "")):
        with pytest.raises(
            ValueError, match="Specify exactly one of username or email"
        ):
            user.authenticate(session, "password", username=username, email=email)


def test_authenticate_and_check_password_run_pbkdf2_for_missing_and_deleted_users(
    session: Session,
) -> None:
    user.add_user(session, "frog", "Frog", "password", "frog@test.test")
    user.add_user(session, "deleted", "Deleted", "password", "deleted@test.test")
    user.delete(session, "deleted")

    # Берём минимум CPU-времени из двух прогонов, чтобы задержки ОС/БД и
    # единичный всплеск CPU не искажали порог.
    baseline_runs = []
    for _ in range(2):
        started = time.process_time()
        status, result = user.authenticate(session, "wrong", username="frog")
        elapsed = time.process_time() - started
        assert not status.is_error
        assert result is None
        baseline_runs.append(elapsed)
    baseline = min(baseline_runs)
    assert baseline > 0.02

    for username, email in (
        ("nobody", None),
        (None, "nobody@test.test"),
        ("deleted", None),
        (None, "deleted@test.test"),
    ):
        started = time.process_time()
        status, result = user.authenticate(
            session, "password", username=username, email=email
        )
        elapsed = time.process_time() - started
        assert not status.is_error
        assert result is None
        assert elapsed >= baseline * 0.4

        started = time.process_time()
        status, ok = user.check_password(
            session, "password", username=username, email=email
        )
        elapsed = time.process_time() - started
        assert not status.is_error
        assert not ok
        assert elapsed >= baseline * 0.4


def test_sub_user_vs_block_user_lost_race_keeps_single_relation(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("frog"), user_row("toad"))
    open_snapshot(session)

    with Session(db_engine) as rival:
        assert not user.block_user(rival, "frog", "toad").is_error
        rival.commit()

    assert not user.sub_user(session, "frog", "toad").is_error
    session.commit()

    _, subs = user.get_sub_user(session, "frog")
    _, blocked = user.get_blacklist_user(session, "frog")
    assert subs == ["toad"]
    assert blocked == []


def test_sub_tag_vs_block_tag_lost_race_keeps_single_relation(
    session: Session, db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("frog"))
    open_snapshot(session)

    with Session(db_engine) as rival:
        assert not user.block_tag(rival, "frog", "games").is_error
        rival.commit()

    assert not user.sub_tag(session, "frog", "games").is_error
    session.commit()

    _, subs = user.get_sub_tag(session, "frog")
    _, blocked = user.get_blacklist_tag(session, "frog")
    assert subs == ["games"]
    assert blocked == []


def test_relation_type_check_constraint_rejects_invalid_value(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    add_user("toad")

    session.add(
        scheme.UserRelation(
            username="frog", target_username="toad", relation_type="invalid"
        )
    )
    with pytest.raises(OperationalError):
        session.flush()
    session.rollback()

    add_user("frog")
    session.add(
        scheme.TagRelation(username="frog", tag_name="games", relation_type="invalid")
    )
    with pytest.raises(OperationalError):
        session.flush()


def test_tag_relation_case_insensitive_switch(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")
    assert not user.sub_tag(session, "frog", "Games").is_error
    assert not user.block_tag(session, "frog", "games").is_error

    rows = session.query(scheme.TagRelation).all()
    assert len(rows) == 1
    assert rows[0].relation_type == RelationType.BLACKLIST.value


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


def test_get_rating_single_query_without_in_clause(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("author")
    add_user("other_author")
    add_user("u1")
    add_user("u2")
    add_user("u3")
    add_user("deleted_user")

    # Активная статья автора: 3 лайка (включая от удалённого позже пользователя)
    # и 1 дизлайк -> +2.
    a1 = article.post(
        session,
        "Active",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    assert not article.like(session, a1, "u1").is_error
    assert not article.like(session, a1, "u2").is_error
    assert not article.like(session, a1, "deleted_user").is_error
    assert not article.dislike(session, a1, "u3").is_error

    # Удалённая статья автора и комментарий автора в ней: не должны учитываться.
    a_deleted = article.post(
        session,
        "Deleted",
        [{"type": "text", "content": "b"}],
        "author",
        {"text": "p", "image": ""},
    )
    assert not article.like(session, a_deleted, "u1").is_error
    assert not article.like(session, a_deleted, "u2").is_error
    _, c_in_deleted_article = comment.add(session, a_deleted, -1, "hidden", "author")
    assert c_in_deleted_article is not None
    assert not comment.like(session, c_in_deleted_article, "u1").is_error
    assert not comment.like(session, c_in_deleted_article, "u2").is_error
    assert not article.delete(session, a_deleted, "author").is_error

    # Комментарии автора в чужой активной статье: активный (+1) и удалённый (0),
    # плюс чужой комментарий для проверки фильтра по author_username.
    a_other = article.post(
        session,
        "Other",
        [{"type": "text", "content": "b"}],
        "other_author",
        {"text": "p", "image": ""},
    )
    _, c1 = comment.add(session, a_other, -1, "active comment", "author")
    _, c_deleted = comment.add(session, a_other, -1, "deleted comment", "author")
    _, c_other = comment.add(session, a_other, -1, "other comment", "other_author")
    assert c1 is not None
    assert c_deleted is not None
    assert c_other is not None
    assert not comment.like(session, c1, "u1").is_error
    assert not comment.like(session, c1, "u2").is_error
    assert not comment.dislike(session, c1, "u3").is_error
    assert not comment.like(session, c_deleted, "u1").is_error
    assert not comment.like(session, c_deleted, "u2").is_error
    assert not comment.delete(session, c_deleted, "other_author").is_error
    assert not comment.like(session, c_other, "u1").is_error

    # Реакции удалённого пользователя продолжают считаться (decisions/0005).
    assert not user.delete(session, "deleted_user").is_error

    # С проверкой существования: 1 SELECT проверки пользователя + 1 SELECT рейтинга.
    with _capture_sql(session) as sql_with_check:
        status, rating = user.get_rating(session, "AUTHOR")
    assert not status.is_error
    assert rating == 3
    assert len(sql_with_check) == 2
    rating_sql = sql_with_check[1].lower()
    assert " in (" not in rating_sql
    assert "join " in rating_sql
    assert "count(" in rating_sql

    # Без проверки существования: строго 1 SELECT без IN (...).
    with _capture_sql(session) as sql_no_check:
        status_nc, rating_nc = user.get_rating(session, "author", check_exists=False)
    assert not status_nc.is_error
    assert rating_nc == 3
    assert len(sql_no_check) == 1
    assert " in (" not in sql_no_check[0].lower()

    # Граничный случай: пользователь без статей и комментариев -> 0 за 1 SELECT.
    with _capture_sql(session) as sql_empty:
        status_empty, rating_empty = user.get_rating(session, "u1", check_exists=False)
    assert not status_empty.is_error
    assert rating_empty == 0
    assert len(sql_empty) == 1
    assert " in (" not in sql_empty[0].lower()

    # Негативный случай: мягко удалённый пользователь -> NotFound без расчёта рейтинга.
    with _capture_sql(session) as sql_deleted:
        status_del, rating_del = user.get_rating(session, "deleted_user")
    assert_error_status(
        status_del,
        ErrorType.NotFound,
        "Cannot find user with username: deleted_user",
    )
    assert rating_del is None
    assert len(sql_deleted) == 1


def test_add_user_reraises_non_duplicate_integrity_error(session: Session) -> None:
    """Нарушение FK (MySQL 1452) при flush в add_user не маскируется под 409."""
    # no_autoflush откладывает сбой FK до явного session.flush() внутри add_user.
    with session.no_autoflush:
        session.add(scheme.UserNameHistory(username="missing_user", old_name="old"))
        with pytest.raises(IntegrityError) as exc_info:
            user.add_user(
                session,
                username="fresh_user",
                nickname="Fresh",
                email="fresh@test.test",
                password="password123",
            )
    assert exc_info.value.orig is not None
    assert exc_info.value.orig.args[0] == 1452


def test_update_email_reraises_non_duplicate_integrity_error(
    session: Session, add_user: Callable[[str], str]
) -> None:
    """Нарушение FK (MySQL 1452) при flush в update_email не маскируется под 409."""
    add_user("frog")

    with session.no_autoflush:
        session.add(scheme.UserNameHistory(username="missing_user", old_name="old"))
        with pytest.raises(IntegrityError) as exc_info:
            user.update_email(session, "frog", "fresh@test.test")
    assert exc_info.value.orig is not None
    assert exc_info.value.orig.args[0] == 1452
