"""
Этот файл служит для хранения тестов на API-методы пути
/users/{username}/subscription: оформление (PUT) и снятие (DELETE) подписки на
пользователя.
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
    AddUserFixture,
)


def test_users_subscription_put(add_user: AddUserFixture) -> None:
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
    endpoint = f"/users/{target_username}/subscription"
    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")
    assert_preflight_allows(endpoint, "DELETE")

    # Проверка, что без токена нельзя подписаться на пользователя.
    assert_error(
        requests.put(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что нельзя подписаться на самого себя (в том числе в другом регистре).
    for self_name in (own_username, own_username.upper()):
        assert_error(
            requests.put(
                f"{LOCALHOST}/users/{self_name}/subscription",
                headers=auth_headers(access_token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            "forbidden",
            "User cannot subscribe to or block themselves",
        )

    # Проверка, что нельзя подписаться на несуществующего или удалённого пользователя.
    for missing in ("nobody", deleted_username):
        assert_error(
            requests.put(
                f"{LOCALHOST}/users/{missing}/subscription",
                headers=auth_headers(access_token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            "not-found",
            f"Cannot find user with username: {missing}",
        )

    # Проверка, что подписка оформляется и сохраняет username в нижнем регистре.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username.upper()}/subscription",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_users", access_token) == [target_username]

    # Проверка идемпотентности: повторный PUT не дублирует и не отменяет подписку.
    assert_ok(
        requests.put(
            LOCALHOST + endpoint,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_users", access_token) == [target_username]

    # Проверка, что подписка автоматически снимает предыдущую блокировку.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username}/blacklist",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            LOCALHOST + endpoint,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_users", access_token) == [target_username]
    assert read_field("/users/me", "blocked_users", access_token) == []


def test_users_subscription_delete(add_user: AddUserFixture) -> None:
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
    endpoint = f"/users/{target_username}/subscription"
    check_endpoint_structure(endpoint, "delete")

    # Проверка, что без токена нельзя снять подписку.
    assert_error(
        requests.delete(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что нельзя снять подписку с несуществующего или удалённого пользователя.
    for missing in ("nobody", deleted_username):
        assert_error(
            requests.delete(
                f"{LOCALHOST}/users/{missing}/subscription",
                headers=auth_headers(access_token),
                timeout=REQUEST_TIMEOUT_S,
            ),
            "not-found",
            f"Cannot find user with username: {missing}",
        )

    # Проверка, что снятие отсутствующей подписки (и на себя) идемпотентно даёт 204.
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/users/{own_username}/subscription",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что подписка снимается, возвращая нейтральное состояние.
    assert_ok(
        requests.put(
            LOCALHOST + endpoint,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            f"{LOCALHOST}/users/{target_username.upper()}/subscription",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_users", access_token) == []

    # Проверка, что DELETE подписки не затрагивает активную блокировку.
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{target_username}/blacklist",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "blocked_users", access_token) == [target_username]
