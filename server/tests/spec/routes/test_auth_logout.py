"""
Этот файл служит для хранения теста на API-метод POST /auth/logout.
Требования: REQ-AUTH-005, REQ-AUTH-007, REQ-AUTH-008, REQ-AUTH-009 (decisions/0012).
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    check_endpoint_structure,
    AddUserFixture,
)


def test_auth_logout_post(add_user: AddUserFixture) -> None:
    endpoint = "/auth/logout"
    check_endpoint_structure(endpoint, "post")

    _, _, _, _, access_token, refresh_token = add_user()
    _, _, _, _, _, other_refresh_token = add_user()

    # Проверка, что без токена нельзя разлогиниться.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что нельзя отозвать чужой refresh_token: метод возвращает 403,
    # а свой access_token и чужой refresh_token остаются рабочими (откат транзакции).
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"refresh_token": other_refresh_token},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Cannot revoke another user's refresh token")
    profile_answer = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(profile_answer)
    other_refresh_answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": other_refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(other_refresh_answer)

    # happy path
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"refresh_token": refresh_token},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что access token отозван.
    profile_answer = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(profile_answer, "invalid-token", "Missing or invalid token")

    # Проверка, что refresh token тоже отозван.
    refresh_answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(refresh_answer, "invalid-token", "Missing or invalid token")

    # Проверка, что при уже отсутствующем/отозванном refresh_token logout всё равно
    # отзывает текущий access_token и отвечает 204 (идемпотентность).
    _, _, _, _, second_access_token, _ = add_user()
    answer = requests.post(
        LOCALHOST + endpoint,
        json={"refresh_token": refresh_token},
        headers=auth_headers(second_access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    profile_answer = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(second_access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(profile_answer, "invalid-token", "Missing or invalid token")
