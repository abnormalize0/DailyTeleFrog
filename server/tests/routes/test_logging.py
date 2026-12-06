"""
Этот файл служит для e2e-проверки логирования HTTP-запросов и лимита
`MAX_CONTENT_LENGTH` (см. decisions/0022-sensible-request-logging.md):
большие тела статей и комментариев не попадают в лог, секреты (включая
`authorization` в любом регистре) не утекают, по логу видны операция,
актор и исход, а запросы свыше 20 МБ отклоняются с 413 Problem Details.
"""

from collections.abc import Callable

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    auth_headers,
    read_server_log,
)

MAX_CONTENT_LENGTH_BYTES = 20 * 1024 * 1024


def test_large_article_and_comment_bodies_not_in_log(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    username, _, _, _, access_token, _ = add_user()
    article_marker = "LARGE_ARTICLE_BODY_MARKER"
    comment_marker = "COMMENT_TEXT_SECRET_MARKER"
    large_body_text = article_marker + ("a" * 100_000)

    article_answer = requests.post(
        LOCALHOST + "/articles",
        headers=auth_headers(access_token),
        json={
            "title": "ArticleTitleMarker",
            "body": {"text": large_body_text},
            "preview": {"text": "PreviewMarker"},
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
        LOCALHOST + "/articles",
        headers=auth_headers(access_token),
        params={"indexes": "0", "include_tags": long_tag},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ok_answer, 200)

    err_answer = requests.get(
        LOCALHOST + "/articles",
        headers=auth_headers(access_token),
        params={"indexes": "not_an_int"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert err_answer.status_code == 422, err_answer.text

    log_text = read_server_log()
    request_lines = [
        line for line in log_text.splitlines() if "Request GET /articles" in line
    ]
    assert request_lines
    assert any("..." in line for line in request_lines)
    assert all(tail_marker not in line for line in request_lines)
    assert f"actor={username}" in log_text
    assert "422" in log_text
    assert "Wrong request parameters structure" in log_text
