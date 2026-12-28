"""
E2e-тесты маршрутов `/users/{username}/blacklist` (`PUT`, `DELETE`).
Спецификация: `REQ-USR-007`, `REQ-USR-011`, `decisions/0021`, `decisions/0024`.
"""

from tests.helpers import AddUserFixture
from tests.spec.routes._relation_helpers import (
    assert_user_relation_delete_contract,
    assert_user_relation_put_contract,
)


def test_users_blacklist_put(add_user: AddUserFixture) -> None:
    assert_user_relation_put_contract(add_user, "blacklist")


def test_users_blacklist_delete(add_user: AddUserFixture) -> None:
    assert_user_relation_delete_contract(add_user, "blacklist")
