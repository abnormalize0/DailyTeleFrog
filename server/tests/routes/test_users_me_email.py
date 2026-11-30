"""
Этот файл служит для хранения теста на API-метод PUT /users/me/email.
"""

from collections.abc import Callable

import requests

from tests.helpers import (
    LOCALHOST,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
    read_server_log,
    REQUEST_TIMEOUT_S,
)


def test_users_me_email_put(add_user: Callable) -> None:
    endpoint = "/users/me/email"
    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")

    _, password, _, initial_email, access_token, refresh_token = add_user()
    _, _, _, other_user_email, _, _ = add_user()
    headers = auth_headers(access_token)

    # Проверка, что без токена email не сменить.
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"password": password, "email": "anon@test.test"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что неверный пароль отклоняется, а email остаётся прежним.
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"password": password + "wrong", "email": "new_email@email.email"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Incorrect password")
    assert read_field("/users/me", "email", access_token) == initial_email

    # Проверка, что формат email валидируется по тем же правилам, что и при регистрации.
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"password": password, "email": "not-an-email"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/email", "detail": "must be a valid email address"}
    ]

    # happy path: email обновляется, а текущая сессия (access и refresh) продолжает работать.
    new_email = "new_email@email.email"
    answer = requests.put(
        LOCALHOST + endpoint,
        json={"password": password, "email": new_email},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    assert read_field("/users/me", "email", access_token) == new_email
    refresh_answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(refresh_answer)
    # Проверка, что пароль не попал в лог сервера.
    assert password not in read_server_log()

    # Проверка входа по новому email.
    login_answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"email": new_email, "password": password},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(login_answer)
    assert login_answer.json()["access_token"]

    # Проверка идемпотентности: повторная передача своего email (в т.ч. в другом
    # регистре) не считается ошибкой.
    for same_email in (new_email, new_email.upper()):
        answer = requests.put(
            LOCALHOST + endpoint,
            json={"password": password, "email": same_email},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(answer, 204)

    # Проверка, что нельзя занять чужой email (в т.ч. в другом регистре).
    for conflict_email in (other_user_email, other_user_email.upper()):
        answer = requests.put(
            LOCALHOST + endpoint,
            json={"password": password, "email": conflict_email},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(
            answer,
            "conflict",
            f"User with email {conflict_email} already exists",
        )
