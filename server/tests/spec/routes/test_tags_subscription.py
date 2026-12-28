"""
E2e-тесты маршрутов `/tags/subscription` (`PUT`, `DELETE`).
Спецификация: `REQ-USR-008`, `REQ-USR-011`, `decisions/0021`, `decisions/0024`.
"""

from tests.helpers import AddUserFixture
from tests.spec.routes._relation_helpers import (
    assert_tag_relation_delete_contract,
    assert_tag_relation_put_contract,
)


def test_tags_subscription_put(add_user: AddUserFixture) -> None:
    assert_tag_relation_put_contract(add_user, "subscription")


def test_tags_subscription_delete(add_user: AddUserFixture) -> None:
    assert_tag_relation_delete_contract(add_user, "subscription")
