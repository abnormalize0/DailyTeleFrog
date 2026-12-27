"""
E2E-тесты защитного ограничения `max_length` на полях аутентификации и проверки
текущего пароля: сервер возвращает 422 `/errors/validation` до обращения к БД и PBKDF2.
"""

from __future__ import annotations

import requests

from src.api.schemas.base import AUTH_FIELD_MAX_LENGTH
from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    STRUCTURE_ERROR,
    assert_error,
    auth_headers,
    AddUserFixture,
)


def test_auth_and_password_fields_reject_over_max_length(
    add_user: AddUserFixture,
) -> None:
    """Проверка, что все эндпоинты auth и проверки пароля отклоняют строки длиннее
    защитного лимита с кодом 422 до обращения к БД и PBKDF2.
    """
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    oversized = "a" * (AUTH_FIELD_MAX_LENGTH + 1)
    expected_detail = f"must be at most {AUTH_FIELD_MAX_LENGTH} characters"

    cases: list[tuple[str, str, dict[str, object], dict[str, str] | None, str]] = [
        (
            "post",
            "/auth/login",
            {"username": oversized, "password": "secret"},
            None,
            "username",
        ),
        (
            "post",
            "/auth/login",
            {"email": oversized, "password": "secret"},
            None,
            "email",
        ),
        (
            "post",
            "/auth/login",
            {"username": "alice", "password": oversized},
            None,
            "password",
        ),
        (
            "post",
            "/auth/refresh",
            {"refresh_token": oversized},
            None,
            "refresh_token",
        ),
        (
            "post",
            "/auth/logout",
            {"refresh_token": oversized},
            headers,
            "refresh_token",
        ),
        (
            "delete",
            "/users/me",
            {"password": oversized},
            headers,
            "password",
        ),
        (
            "put",
            "/users/me/email",
            {"password": oversized, "email": "new@example.com"},
            headers,
            "password",
        ),
        (
            "put",
            "/users/me/password",
            {"previous_password": oversized, "new_password": "newpassword123"},
            headers,
            "previous_password",
        ),
    ]

    for method, endpoint, payload, req_headers, field_name in cases:
        answer = requests.request(
            method,
            LOCALHOST + endpoint,
            json=payload,
            headers=req_headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", STRUCTURE_ERROR)
        assert answer.json()["errors"] == [
            {"pointer": f"/{field_name}", "detail": expected_detail}
        ], (method, endpoint, field_name, answer.json())

    # Проверка граничного значения: строка ровно `AUTH_FIELD_MAX_LENGTH` символов
    # проходит валидацию схемы и доходит до проверки учётных данных (401, не 422).
    boundary_answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": "nobody", "password": "a" * AUTH_FIELD_MAX_LENGTH},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(boundary_answer, "invalid-credentials", "Incorrect login or password")
