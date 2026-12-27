"""
Этот файл служит для e2e-проверки логирования HTTP-запросов и лимита
`MAX_CONTENT_LENGTH` (см. decisions/0030-redact-error-response-logs.md):
большие тела статей и комментариев не попадают в лог, секреты (включая
`authorization` в любом регистре) и отражённые значения полей из ответов
с ошибками не утекают, по логу видны операция, актор, статус и тип ошибки,
а запросы свыше 2 МиБ отклоняются с 413 Problem Details.
"""

from collections.abc import Callable

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    STRUCTURE_ERROR,
    assert_error,
    assert_ok,
    auth_headers,
    read_server_log,
)

MAX_CONTENT_LENGTH_BYTES = 2 * 1024 * 1024


def test_large_article_and_comment_bodies_not_in_log(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    username, _, _, _, access_token, _ = add_user()
    article_marker = "LARGE_ARTICLE_BODY_MARKER"
    comment_marker = "COMMENT_TEXT_SECRET_MARKER"
    large_block = article_marker + ("a" * (2048 - len(article_marker)))
    large_blocks = [{"type": "text", "content": large_block} for _ in range(50)]

    article_answer = requests.post(
        LOCALHOST + "/articles",
        headers=auth_headers(access_token),
        json={
            "title": "ArticleTitleMarker",
            "body": large_blocks,
            "preview_text": "PreviewMarker",
            "tags": ["logging"],
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(article_answer, 201)
    article_id = article_answer.json()["article_id"]

    comment_answer = requests.post(
        f"{LOCALHOST}/articles/{article_id}/comments",
        headers=auth_headers(access_token),
        json={"text": comment_marker, "parent": -1},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(comment_answer, 201)

    log_text = read_server_log()
    assert article_marker not in log_text
    assert "ArticleTitleMarker" not in log_text
    assert "PreviewMarker" not in log_text
    assert comment_marker not in log_text
    assert len(log_text) < 20_000
    assert "POST /articles" in log_text
    assert f"POST /articles/{article_id}/comments" in log_text
    assert f"actor={username}" in log_text
    assert f"location=/articles/{article_id}" in log_text


def test_secrets_and_case_insensitive_authorization_not_in_log(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    username, secret_password, _, _, access_token, refresh_token = add_user()

    for header_name in ("authorization", "AUTHORIZATION", "Authorization"):
        me_answer = requests.get(
            LOCALHOST + "/users/me",
            headers={header_name: f"Bearer {access_token}"},
            params={"requested_data": ["nickname"]},
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(me_answer, 200)

    refresh_answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(refresh_answer, 200)
    new_tokens = refresh_answer.json()

    log_text = read_server_log()
    assert secret_password not in log_text
    assert access_token not in log_text
    assert refresh_token not in log_text
    assert new_tokens["access_token"] not in log_text
    assert new_tokens["refresh_token"] not in log_text
    assert f"actor={username}" in log_text


def test_request_exceeding_max_content_length_returns_413_problem_details(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    _, _, _, _, access_token, _ = add_user()
    payload_marker = "OVERSIZED_PAYLOAD_MARKER"
    oversized_body = (
        '{"data":"' + payload_marker + ("x" * (MAX_CONTENT_LENGTH_BYTES + 1024)) + '"}'
    ).encode("ascii")

    answer = requests.post(
        LOCALHOST + "/articles",
        headers={
            **auth_headers(access_token),
            "Content-Type": "application/json",
        },
        data=oversized_body,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert answer.status_code == 413, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == "about:blank"
    assert problem["status"] == 413
    assert problem["title"]
    assert problem["detail"]

    log_text = read_server_log()
    assert payload_marker not in log_text
    assert len(log_text) < 20_000


def test_long_query_truncated_and_error_logged(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    username, _, _, _, access_token, _ = add_user()
    tail_marker = "QUERY_TAIL_SHOULD_BE_TRUNCATED"
    long_tag = ("t" * 600) + tail_marker

    ok_answer = requests.get(
        LOCALHOST + "/articles/new",
        headers=auth_headers(access_token),
        params={"include_tags": long_tag},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_answer, 200)

    err_answer = requests.get(
        LOCALHOST + "/articles/new",
        headers=auth_headers(access_token),
        params={"limit": "not_an_int"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(err_answer, "validation", STRUCTURE_ERROR)
    assert err_answer.json()["errors"] == [
        {"pointer": "/limit", "detail": "must be int"}
    ]

    log_text = read_server_log()
    request_lines = [
        line for line in log_text.splitlines() if "Request GET /articles/new" in line
    ]
    assert request_lines
    assert any("..." in line for line in request_lines)
    assert all(tail_marker not in line for line in request_lines)
    assert f"actor={username}" in log_text
    assert "422" in log_text
    assert "error_type=/errors/validation" in log_text
    assert "error_title='Invalid request parameters'" in log_text
    assert "Wrong request parameters structure" not in log_text


def test_email_conflict_response_not_leaked_to_log(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    """Проверяет, что конфликт email на POST /users и PUT /users/me/email
    сохраняет полный 409 Problem Details для клиента, но не пишет email
    в лог сервера, сохраняя метод, статус и тип ошибки.
    """
    owner_username, _, _, _, _, _ = add_user()
    _, second_password, _, _, second_access_token, _ = add_user()
    conflict_email = f"audit_email_marker_{owner_username}@example.com"
    conflict_username = f"conflict_user_{owner_username}"

    # Создаём пользователя с уникальным синтетическим email-маркером.
    first_reg = requests.post(
        LOCALHOST + "/users",
        json={
            "username": conflict_username,
            "nickname": "ConflictOwner",
            "email": conflict_email,
            "password": "Password123!",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(first_reg, 201)

    # 1. Конфликт email при регистрации POST /users.
    dup_email_reg = requests.post(
        LOCALHOST + "/users",
        json={
            "username": f"other_{owner_username}",
            "nickname": "OtherUser",
            "email": conflict_email,
            "password": "Password123!",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(
        dup_email_reg,
        "conflict",
        f"User with email {conflict_email} already exists",
    )

    # 2. Конфликт email при смене адреса PUT /users/me/email.
    dup_email_put = requests.put(
        LOCALHOST + "/users/me/email",
        headers=auth_headers(second_access_token),
        json={"password": second_password, "email": conflict_email},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(
        dup_email_put,
        "conflict",
        f"User with email {conflict_email} already exists",
    )

    log_text = read_server_log()
    assert conflict_email not in log_text
    assert second_password not in log_text
    assert "Password123!" not in log_text

    result_lines = [
        line for line in log_text.splitlines() if "Result: 409 CONFLICT" in line
    ]
    assert any(
        "POST /users" in line
        and "error_type=/errors/conflict" in line
        and "error_title='Resource conflict'" in line
        for line in result_lines
    )
    assert any(
        "PUT /users/me/email" in line
        and "error_type=/errors/conflict" in line
        and "error_title='Resource conflict'" in line
        for line in result_lines
    )


def test_request_size_boundary_and_content_type_priority() -> None:
    """Проверяет границу MAX_CONTENT_LENGTH (2 МиБ и 2 МиБ + 1) для JSON и text/plain,
    приоритет 413 над 400 при превышении лимита и отсутствие маркеров тела в логе.
    """
    json_exact_marker = "BOUNDARY_JSON_EXACT_MARKER"
    json_over_marker = "BOUNDARY_JSON_OVER_MARKER"
    plain_under_marker = "BOUNDARY_PLAIN_UNDER_MARKER"
    plain_exact_marker = "BOUNDARY_PLAIN_EXACT_MARKER"
    plain_over_marker = "BOUNDARY_PLAIN_OVER_MARKER"

    def _make_json_payload(marker: str, total_bytes: int) -> bytes:
        prefix = f'{{"username":"{marker}'
        suffix = '","password":"Password123!"}'
        pad_len = total_bytes - len(prefix) - len(suffix)
        assert pad_len >= 0
        payload = (prefix + ("a" * pad_len) + suffix).encode("ascii")
        assert len(payload) == total_bytes
        return payload

    def _make_plain_payload(marker: str, total_bytes: int) -> bytes:
        pad_len = total_bytes - len(marker)
        assert pad_len >= 0
        payload = (marker + ("b" * pad_len)).encode("ascii")
        assert len(payload) == total_bytes
        return payload

    # 1. text/plain под лимитом -> 400 /errors/bad-request.
    plain_under = requests.post(
        LOCALHOST + "/auth/login",
        headers={"Content-Type": "text/plain"},
        data=_make_plain_payload(plain_under_marker, 128),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(plain_under, "bad-request", "Request body must be a JSON object")

    # 2. text/plain ровно на границе 2 МиБ -> 400 /errors/bad-request.
    plain_exact = requests.post(
        LOCALHOST + "/auth/login",
        headers={"Content-Type": "text/plain"},
        data=_make_plain_payload(plain_exact_marker, MAX_CONTENT_LENGTH_BYTES),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(plain_exact, "bad-request", "Request body must be a JSON object")

    # 3. text/plain на 1 байт больше 2 МиБ -> 413 Problem Details (413 > 400).
    plain_over = requests.post(
        LOCALHOST + "/auth/login",
        headers={"Content-Type": "text/plain"},
        data=_make_plain_payload(plain_over_marker, MAX_CONTENT_LENGTH_BYTES + 1),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert plain_over.status_code == 413, plain_over.text
    assert plain_over.headers["Content-Type"] == "application/problem+json"
    plain_over_problem = plain_over.json()
    assert plain_over_problem["type"] == "about:blank"
    assert plain_over_problem["status"] == 413
    assert plain_over_problem["title"]
    assert plain_over_problem["detail"]

    # 4. Синтаксически корректный JSON ровно 2 МиБ -> проходит лимит размера (не 413)
    # и отклоняется валидацией длины username с 422 /errors/validation.
    json_exact = requests.post(
        LOCALHOST + "/auth/login",
        headers={"Content-Type": "application/json"},
        data=_make_json_payload(json_exact_marker, MAX_CONTENT_LENGTH_BYTES),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(json_exact, "validation", STRUCTURE_ERROR)
    assert json_exact.json()["errors"] == [
        {"pointer": "/username", "detail": "must be at most 1024 characters"}
    ]

    # 5. Синтаксически корректный JSON на 1 байт больше 2 МиБ -> 413 Problem Details.
    json_over = requests.post(
        LOCALHOST + "/auth/login",
        headers={"Content-Type": "application/json"},
        data=_make_json_payload(json_over_marker, MAX_CONTENT_LENGTH_BYTES + 1),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert json_over.status_code == 413, json_over.text
    assert json_over.headers["Content-Type"] == "application/problem+json"
    json_over_problem = json_over.json()
    assert json_over_problem["type"] == "about:blank"
    assert json_over_problem["status"] == 413
    assert json_over_problem["title"]
    assert json_over_problem["detail"]

    log_text = read_server_log()
    for marker in (
        json_exact_marker,
        json_over_marker,
        plain_under_marker,
        plain_exact_marker,
        plain_over_marker,
    ):
        assert marker not in log_text
    assert "Result: 413 Request Entity Too Large" in log_text
    assert "Result: 400 BAD REQUEST" in log_text
    assert "Result: 422 UNPROCESSABLE" in log_text
