"""
Этот файл служит для хранения unit-тестов src/db/rows.py на настоящей MySQL: повторная
вставка строки-связи не должна мешать остальным изменениям транзакции.
"""

from collections.abc import Callable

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
