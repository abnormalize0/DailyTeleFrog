"""
Общие e2e-хелперы для зеркальных тестов подписок и чёрного списка пользователей
и тегов (`REQ-USR-007`, `REQ-USR-008`, `decisions/0021`, `decisions/0024`).
"""

from typing import Literal

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddUserFixture,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
)

RelationKind = Literal["subscription", "blacklist"]


def _user_list_field(kind: RelationKind) -> str:
    return "sub_users" if kind == "subscription" else "blocked_users"


def _tag_list_field(kind: RelationKind) -> str:
    return "sub_tags" if kind == "subscription" else "blocked_tags"


def assert_user_relation_put_contract(
    add_user: AddUserFixture, kind: RelationKind
) -> None:
    """Проверяет PUT /users/{username}/<kind>: 401, 403 на себя, 404 на
    несуществующего/удалённого, регистронезависимость, идемпотентность и снятие
    противоположной связи.
    """
    opposite: RelationKind = "blacklist" if kind == "subscription" else "subscription"
    own_username, _, _, _, access_token, _ = add_user()
    target_username, _, _, _, _, _ = add_user()
    deleted_username, deleted_password, _, _, deleted_token, _ = add_user()
    assert_ok(
        requests.delete(
            LOCALHOST + "/users/me",
            json={"password": deleted_password},
            headers=auth_headers(deleted_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    endpoint = f"/users/{target_username}/{kind}"
    headers = auth_headers(access_token)
    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")
    assert_preflight_allows(endpoint, "DELETE")

    assert_error(
        requests.put(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )
    for self_name in (own_username, own_username.upper()):
        assert_error(
            requests.put(
                f"{LOCALHOST}/users/{self_name}/{kind}",
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "forbidden",
            "User cannot subscribe to or block themselves",
        )
    for missing in ("nobody", deleted_username):
        assert_error(
            requests.put(
                f"{LOCALHOST}/users/{missing}/{kind}",
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "not-found",
            f"Cannot find user with username: {missing}",
        )

    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username.upper()}/{kind}",
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", _user_list_field(kind), access_token) == [
        target_username
    ]
    assert_ok(
        requests.put(LOCALHOST + endpoint, headers=headers, timeout=REQUEST_TIMEOUT_S),
        204,
    )
    assert read_field("/users/me", _user_list_field(kind), access_token) == [
        target_username
    ]

    # Переключение с противоположной связи.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username}/{opposite}",
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(LOCALHOST + endpoint, headers=headers, timeout=REQUEST_TIMEOUT_S),
        204,
    )
    assert read_field("/users/me", _user_list_field(kind), access_token) == [
        target_username
    ]
    assert read_field("/users/me", _user_list_field(opposite), access_token) == []


def assert_user_relation_delete_contract(
    add_user: AddUserFixture, kind: RelationKind
) -> None:
    """Проверяет DELETE /users/{username}/<kind>: 401, 404, идемпотентность
    (включая на себя), снятие в любом регистре и сохранность противоположной связи.
    """
    opposite: RelationKind = "blacklist" if kind == "subscription" else "subscription"
    own_username, _, _, _, access_token, _ = add_user()
    target_username, _, _, _, _, _ = add_user()
    deleted_username, deleted_password, _, _, deleted_token, _ = add_user()
    assert_ok(
        requests.delete(
            LOCALHOST + "/users/me",
            json={"password": deleted_password},
            headers=auth_headers(deleted_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    endpoint = f"/users/{target_username}/{kind}"
    headers = auth_headers(access_token)
    check_endpoint_structure(endpoint, "delete")

    assert_error(
        requests.delete(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )
    for missing in ("nobody", deleted_username):
        assert_error(
            requests.delete(
                f"{LOCALHOST}/users/{missing}/{kind}",
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "not-found",
            f"Cannot find user with username: {missing}",
        )
    for path in (endpoint, f"/users/{own_username}/{kind}"):
        assert_ok(
            requests.delete(
                LOCALHOST + path, headers=headers, timeout=REQUEST_TIMEOUT_S
            ),
            204,
        )

    assert_ok(
        requests.put(LOCALHOST + endpoint, headers=headers, timeout=REQUEST_TIMEOUT_S),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/users/{target_username.upper()}/{kind}",
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", _user_list_field(kind), access_token) == []

    # DELETE не затрагивает противоположную связь.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username}/{opposite}",
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint, headers=headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field("/users/me", _user_list_field(opposite), access_token) == [
        target_username
    ]


def assert_tag_relation_put_contract(
    add_user: AddUserFixture, kind: RelationKind
) -> None:
    """Проверяет PUT /tags/<kind>: 401, валидацию тега, спецсимволы и 64 символа,
    идемпотентность и снятие противоположной связи по collation MySQL.
    """
    opposite: RelationKind = "blacklist" if kind == "subscription" else "subscription"
    endpoint = f"/tags/{kind}"
    opposite_endpoint = f"/tags/{opposite}"
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")
    assert_preflight_allows(endpoint, "DELETE")

    assert_error(
        requests.put(
            LOCALHOST + endpoint, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )
    for invalid_tag in ("", "   ", "\u200b", "tag\n", "т" * 65):
        assert_error(
            requests.put(
                LOCALHOST + endpoint,
                params={"tag": invalid_tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            "Wrong request parameters structure",
        )

    special_tag = "C/C++?v=1#rpg"
    max_len_tag = "т" * 64
    for tag in (special_tag, max_len_tag, special_tag):
        assert_ok(
            requests.put(
                LOCALHOST + endpoint,
                params={"tag": tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
    saved = read_field("/users/me", _tag_list_field(kind), access_token)
    assert isinstance(saved, list) and sorted(saved) == sorted(
        [special_tag, max_len_tag]
    )

    assert_ok(
        requests.put(
            LOCALHOST + opposite_endpoint,
            params={"tag": "Games"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            LOCALHOST + endpoint,
            params={"tag": "games"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", _tag_list_field(opposite), access_token) == []
    after = read_field("/users/me", _tag_list_field(kind), access_token)
    assert isinstance(after, list) and "Games" in after


def assert_tag_relation_delete_contract(
    add_user: AddUserFixture, kind: RelationKind
) -> None:
    """Проверяет DELETE /tags/<kind>: 401, 422, идемпотентность, снятие в другом
    регистре и сохранность противоположной связи.
    """
    opposite: RelationKind = "blacklist" if kind == "subscription" else "subscription"
    endpoint = f"/tags/{kind}"
    opposite_endpoint = f"/tags/{opposite}"
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(endpoint, "delete")

    assert_error(
        requests.delete(
            LOCALHOST + endpoint, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )
    for invalid_tag in ("", "   ", "т" * 65):
        assert_error(
            requests.delete(
                LOCALHOST + endpoint,
                params={"tag": invalid_tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            "Wrong request parameters structure",
        )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            params={"tag": "missing"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    assert_ok(
        requests.put(
            LOCALHOST + endpoint,
            params={"tag": "Action/RPG"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            params={"tag": "action/rpg"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", _tag_list_field(kind), access_token) == []

    assert_ok(
        requests.put(
            LOCALHOST + opposite_endpoint,
            params={"tag": "spoilers"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            params={"tag": "spoilers"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", _tag_list_field(opposite), access_token) == [
        "spoilers"
    ]
