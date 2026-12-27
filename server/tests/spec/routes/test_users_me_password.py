"""
Этот файл служит для хранения теста на API-метод PUT /users/me/password.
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
    read_server_log,
    AddUserFixture,
)


def test_users_me_password_put(add_user: AddUserFixture) -> None:
    endpoint = "/users/me/password"
    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")

    username, password, _, _, access_token, _ = add_user()

    # wrong previous password must be rejected
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"previous_password": password + "wrong", "new_password": "new_password"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Incorrect password")
    login_answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": username, "password": password},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(login_answer)

    # happy path
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"previous_password": password, "new_password": "new_password"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    login_answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": username, "password": "new_password"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(login_answer)

    # Проверка, что смена пароля отзывает старый access token.
    answer = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что слишком короткий пароль не применяется: иначе правило регистрации
    # обходилось бы сменой пароля.
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"previous_password": "new_password", "new_password": "short"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/new_password", "detail": "must be at least 8 characters"}
    ]

    # Проверка, что без токена пароль не сменить.
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"previous_password": "new_password", "new_password": "other_password"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")


def test_users_me_password_put_revokes_refresh_and_redacts_logs(
    add_user: AddUserFixture,
) -> None:
    _, password, _, _, access_token, refresh_token = add_user()
    new_password = "SecretNewPassword_77!"

    answer = requests.put(
        LOCALHOST + "/users/me/password",
        json={"previous_password": password, "new_password": new_password},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что смена пароля отзывает refresh_token.
    answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что ни старый, ни новый пароль не попали в лог сервера.
    log_text = read_server_log()
    assert password not in log_text
    assert new_password not in log_text
