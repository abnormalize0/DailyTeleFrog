"""
Этот файл служит для хранения unit-тестов src/db/rows.py на настоящей MySQL: повторная
вставка строки-связи не должна мешать остальным изменениям транзакции.
"""

from collections.abc import Callable

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.conftest import CommitRows
from src.db import rows, scheme
from src.tests.helpers import open_snapshot, user_row


def test_add_if_missing_adds_row_once(
    session: Session, add_user: Callable[[str], str]
) -> None:
    add_user("frog")

    for _ in range(2):
        rows.add_if_missing(
            session, scheme.UserNameHistory, username="frog", old_name="old_frog"
        )

    assert session.query(scheme.UserNameHistory).count() == 1


def test_add_if_missing_lost_race_keeps_transaction(
    session: Session, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("frog"))
    open_snapshot(session)
    commit_rows(scheme.UserNameHistory(username="frog", old_name="old_frog"))
    user = session.get(scheme.User, "frog")
    assert user is not None
    user.nickname = "changed_before_insert"
    session.flush()

    rows.add_if_missing(
        session, scheme.UserNameHistory, username="frog", old_name="old_frog"
    )
    session.commit()

    # Читается новая транзакция: изменение до вставки должно пережить конфликт.
    updated_user = session.get(scheme.User, "frog")
    assert updated_user is not None
    assert updated_user.nickname == "changed_before_insert"
    assert session.query(scheme.UserNameHistory).count() == 1


def test_add_if_missing_reraises_non_duplicate_integrity_error(
    session: Session,
) -> None:
    # Нарушение FOREIGN KEY (код 1452) не должно маскироваться под дубликат (1062).
    with pytest.raises(IntegrityError) as exc_info:
        rows.add_if_missing(
            session, scheme.UserNameHistory, username="missing_user", old_name="old"
        )
    assert exc_info.value.orig is not None
    assert exc_info.value.orig.args[0] == 1452


def test_is_duplicate_entry_error_checks_mysql_errno() -> None:
    dup = IntegrityError("INSERT ...", {}, Exception(1062, "Duplicate entry"))
    fk = IntegrityError("INSERT ...", {}, Exception(1452, "Foreign key fails"))
    check = IntegrityError("INSERT ...", {}, Exception(3819, "Check constraint"))
    empty_args = IntegrityError("INSERT ...", {}, Exception())
    no_orig = IntegrityError("INSERT ...", {}, BaseException())
    no_orig.orig = None

    assert rows.is_duplicate_entry_error(dup) is True
    assert rows.is_duplicate_entry_error(fk) is False
    assert rows.is_duplicate_entry_error(check) is False
    assert rows.is_duplicate_entry_error(empty_args) is False
    assert rows.is_duplicate_entry_error(no_orig) is False

    # extract_duplicate_key_name корректно обрабатывает не-1062 и пустой orig.
    assert rows.extract_duplicate_key_name(fk) is None
    assert rows.extract_duplicate_key_name(no_orig) is None
    bad_msg = IntegrityError("INSERT ...", {}, Exception(1062, 123))
    assert rows.extract_duplicate_key_name(bad_msg) is None
    key_err = IntegrityError(
        "INSERT ...", {}, Exception(1062, "Duplicate entry 'x' for key 'users.email'")
    )
    assert rows.extract_duplicate_key_name(key_err) == "users.email"
