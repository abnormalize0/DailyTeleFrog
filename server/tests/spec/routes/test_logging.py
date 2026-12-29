"""
E2e-проверка компактного логирования HTTP-запросов и лимита `MAX_CONTENT_LENGTH`
(`2 МиБ`, приоритет `413 > 400 > 422`, редакция секретов, тел и `detail`/`errors`).
Спецификация: `REQ-SYS-004`, `REQ-SYS-007`, `decisions/0030`, `decisions/0032`.
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    STRUCTURE_ERROR,
    AddUserFixture,
    assert_error,
    assert_ok,
    auth_headers,
    read_server_log,
)

MAX_CONTENT_LENGTH_BYTES = 2 * 1024 * 1024


def test_logging_redacts_bodies_secrets_queries_and_errors(
    add_user: AddUserFixture,
) -> None:
    """REQ-SYS-007: тела статей/комментариев, секреты (Authorization в любом
    регистре, пароли, токены), длинные query и detail/errors ошибок не утекают в лог.
    """
    username, secret_password, _, _, access_token, refresh_token = add_user()
    _, second_password, _, _, second_access_token, _ = add_user()
    headers = auth_headers(access_token)

    # 1. Большое тело статьи и комментарий не попадают в лог.
    article_marker = "LARGE_ARTICLE_BODY_MARKER"
    comment_marker = "COMMENT_TEXT_SECRET_MARKER"
    large_block = article_marker + ("a" * (2048 - len(article_marker)))
    art_resp = requests.post(
        LOCALHOST + "/articles",
        headers=headers,
        json={
            "title": "ArticleTitleMarker",
            "body": [{"type": "text", "content": large_block} for _ in range(50)],
            "preview_text": "PreviewMarker",
            "tags": ["logging"],
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(art_resp, 201)
    article_id = art_resp.json()["article_id"]
    assert_ok(
        requests.post(
            f"{LOCALHOST}/articles/{article_id}/comments",
            headers=headers,
            json={"text": comment_marker, "parent": -1},
            timeout=REQUEST_TIMEOUT_S,
        ),
        201,
    )

    # 2. Заголовок Authorization в разных регистрах и refresh_token не утекают.
    for header_name in ("authorization", "AUTHORIZATION", "Authorization"):
        assert_ok(
            requests.get(
                LOCALHOST + "/users/me",
                headers={header_name: f"Bearer {access_token}"},
                params={"requested_data": ["nickname"]},
                timeout=REQUEST_TIMEOUT_S,
            ),
            200,
        )
    ref_resp = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(ref_resp, 200)
    new_tokens = ref_resp.json()

    # 3. Усечение длинного query (>512) и логирование 422 без detail/errors.
    tail_marker = "QUERY_TAIL_SHOULD_BE_TRUNCATED"
    assert_ok(
        requests.get(
            LOCALHOST + "/articles/new",
            headers=auth_headers(new_tokens["access_token"]),
            params={"include_tags": ("t" * 600) + tail_marker},
            timeout=REQUEST_TIMEOUT_S,
        ),
        200,
    )
    assert_error(
        requests.get(
            LOCALHOST + "/articles/new",
            headers=auth_headers(new_tokens["access_token"]),
            params={"limit": "not_an_int"},
            timeout=REQUEST_TIMEOUT_S,
        ),
        "validation",
        STRUCTURE_ERROR,
        errors=[{"pointer": "/limit", "detail": "must be int"}],
    )

    # 4. Конфликт email (409) на POST /users и PUT /users/me/email не утекает в лог.
    conflict_email = f"audit_email_marker_{username}@example.com"
    assert_ok(
        requests.post(
            LOCALHOST + "/users",
            json={
                "username": f"conflict_user_{username}",
                "nickname": "ConflictOwner",
                "email": conflict_email,
                "password": "Password123!",
            },
            timeout=REQUEST_TIMEOUT_S,
        ),
        201,
    )
    assert_error(
        requests.post(
            LOCALHOST + "/users",
            json={
                "username": f"other_{username}",
                "nickname": "OtherUser",
                "email": conflict_email,
                "password": "Password123!",
            },
            timeout=REQUEST_TIMEOUT_S,
        ),
        "conflict",
        f"User with email {conflict_email} already exists",
    )
    assert_error(
        requests.put(
            LOCALHOST + "/users/me/email",
            headers=auth_headers(second_access_token),
            json={"password": second_password, "email": conflict_email},
            timeout=REQUEST_TIMEOUT_S,
        ),
        "conflict",
        f"User with email {conflict_email} already exists",
    )

    log_text = read_server_log()
    for secret in (
        article_marker,
        "ArticleTitleMarker",
        "PreviewMarker",
        comment_marker,
        secret_password,
        second_password,
        "Password123!",
        access_token,
        refresh_token,
        new_tokens["access_token"],
        new_tokens["refresh_token"],
        tail_marker,
        conflict_email,
        "Wrong request parameters structure",
    ):
        assert secret not in log_text
    assert len(log_text) < 25_000
    assert f"actor={username}" in log_text
    assert f"location=/articles/{article_id}" in log_text
    assert "error_type=/errors/validation" in log_text
    assert "error_type=/errors/conflict" in log_text
    assert any(
        "Request GET /articles/new" in line and "..." in line
        for line in log_text.splitlines()
    )


def test_request_size_limit_and_413_priority(add_user: AddUserFixture) -> None:
    """REQ-SYS-004: лимит 2 МиБ (граница 2 МиБ и 2 МиБ + 1), приоритет 413 > 400 > 422
    и отсутствие утечки маркеров тела в лог.
    """
    _, _, _, _, access_token, _ = add_user()

    def _json_payload(marker: str, total: int) -> bytes:
        prefix = f'{{"username":"{marker}'
        suffix = '","password":"Password123!"}'
        return (prefix + ("a" * (total - len(prefix) - len(suffix))) + suffix).encode(
            "ascii"
        )

    def _plain_payload(marker: str, total: int) -> bytes:
        return (marker + ("b" * (total - len(marker)))).encode("ascii")

    markers = (
        "BOUNDARY_JSON_EXACT",
        "BOUNDARY_JSON_OVER",
        "BOUNDARY_PLAIN_UNDER",
        "BOUNDARY_PLAIN_EXACT",
        "BOUNDARY_PLAIN_OVER",
        "OVERSIZED_ART_BODY",
    )

    # text/plain под лимитом и на границе 2 МиБ -> 400; +1 байт -> 413 (413 > 400).
    for marker, size in ((markers[2], 128), (markers[3], MAX_CONTENT_LENGTH_BYTES)):
        assert_error(
            requests.post(
                LOCALHOST + "/auth/login",
                headers={"Content-Type": "text/plain"},
                data=_plain_payload(marker, size),
                timeout=REQUEST_TIMEOUT_S,
            ),
            "bad-request",
            "Request body must be a JSON object",
        )

    for url, req_headers, payload in (
        (
            LOCALHOST + "/auth/login",
            {"Content-Type": "text/plain"},
            _plain_payload(markers[4], MAX_CONTENT_LENGTH_BYTES + 1),
        ),
        (
            LOCALHOST + "/auth/login",
            {"Content-Type": "application/json"},
            _json_payload(markers[1], MAX_CONTENT_LENGTH_BYTES + 1),
        ),
        (
            LOCALHOST + "/articles",
            {**auth_headers(access_token), "Content-Type": "application/json"},
            _json_payload(markers[5], MAX_CONTENT_LENGTH_BYTES + 1024),
        ),
    ):
        resp = requests.post(
            url, headers=req_headers, data=payload, timeout=REQUEST_TIMEOUT_S
        )
        assert resp.status_code == 413, resp.text
        assert resp.headers["Content-Type"] == "application/problem+json"
        assert resp.json()["type"] == "about:blank"

    # JSON ровно 2 МиБ проходит лимит и доходит до валидации (422).
    assert_error(
        requests.post(
            LOCALHOST + "/auth/login",
            headers={"Content-Type": "application/json"},
            data=_json_payload(markers[0], MAX_CONTENT_LENGTH_BYTES),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "validation",
        STRUCTURE_ERROR,
        errors=[{"pointer": "/username", "detail": "must be at most 1024 characters"}],
    )

    log_text = read_server_log()
    for marker in markers:
        assert marker not in log_text
    assert "Result: 413 Request Entity Too Large" in log_text
    assert "Result: 400 BAD REQUEST" in log_text
    assert "Result: 422 UNPROCESSABLE" in log_text


def test_chunked_request_size_limit_and_413_priority(
    add_user: AddUserFixture,
) -> None:
    """REQ-SYS-004: реальный HTTP/1.1 Transfer-Encoding: chunked соблюдает лимит
    2 МиБ (2 МиБ принимается, 2 МиБ + 1 -> 413 на POST /articles, GET /health и
    GET /articles/new, без записи в БД и утечек в лог), а не-JSON chunked на
    JSON-маршруте отклоняется 400 по decisions/0030.
    """
    from collections.abc import Iterator

    _, _, _, _, access_token, _ = add_user()

    def _chunked(data: bytes, chunk_size: int = 65_536) -> Iterator[bytes]:
        for offset in range(0, len(data), chunk_size):
            yield data[offset : offset + chunk_size]

    article_prefix = (
        b'{"title":"ChunkedArticle","body":[{"type":"text","content":"'
        b'CHUNKED_BODY_SECRET_MARKER"}],"preview_text":"preview","tags":["chunked"]}'
    )
    valid_json_over = article_prefix + (
        b" " * (MAX_CONTENT_LENGTH_BYTES + 1 - len(article_prefix))
    )
    long_str_prefix = b'{"title":"CHUNKED_LONG_SECRET_'
    long_str_suffix = b'"}'
    long_str_over = (
        long_str_prefix
        + (
            b"a"
            * (
                MAX_CONTENT_LENGTH_BYTES
                + 1
                - len(long_str_prefix)
                - len(long_str_suffix)
            )
        )
        + long_str_suffix
    )
    auth_json_headers = {
        **auth_headers(access_token),
        "Content-Type": "application/json",
    }

    # AC-01: chunked JSON > 2 МиБ (валидный JSON + пробелы и длинная JSON-строка)
    # возвращает 413 about:blank и не создаёт статью в БД.
    for payload in (valid_json_over, long_str_over):
        resp_over = requests.post(
            LOCALHOST + "/articles",
            headers=auth_json_headers,
            data=_chunked(payload),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert resp_over.status_code == 413, resp_over.text
        assert resp_over.headers["Content-Type"] == "application/problem+json"
        assert resp_over.json()["type"] == "about:blank"

    feed_after_413 = requests.get(
        LOCALHOST + "/articles/new",
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(feed_after_413, 200)
    assert feed_after_413.json()["articles"] == []

    # AC-02: GET /health и GET /articles/new (require_no_params / parse_query)
    # отклоняют chunked > 2 МиБ с 413 (не 422); пустой chunked на /health -> 200.
    plain_over = b"CHUNKED_HEALTH_SECRET_" + (
        b"x" * (MAX_CONTENT_LENGTH_BYTES + 1 - len(b"CHUNKED_HEALTH_SECRET_"))
    )
    for url, content_type in (
        (LOCALHOST + "/health", "text/plain"),
        (LOCALHOST + "/health", "application/json"),
        (LOCALHOST + "/articles/new", "text/plain"),
    ):
        resp_no_body_413 = requests.get(
            url,
            headers={"Content-Type": content_type},
            data=_chunked(plain_over),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert resp_no_body_413.status_code == 413, resp_no_body_413.text
        assert resp_no_body_413.headers["Content-Type"] == "application/problem+json"
        assert resp_no_body_413.json()["type"] == "about:blank"

    resp_health_empty = requests.get(
        LOCALHOST + "/health",
        data=_chunked(b""),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(resp_health_empty, 200)
    assert resp_health_empty.json() == {"status": "ok"}

    # AC-02: валидный chunked JSON ровно 2 МиБ принимается штатно (201 Created).
    valid_json_exact = article_prefix + (
        b" " * (MAX_CONTENT_LENGTH_BYTES - len(article_prefix))
    )
    resp_exact = requests.post(
        LOCALHOST + "/articles",
        headers=auth_json_headers,
        data=_chunked(valid_json_exact),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(resp_exact, 201)
    assert isinstance(resp_exact.json()["article_id"], int)

    # AC-03: не-JSON chunked на JSON-маршруте отклоняется 400 без чтения потока.
    assert_error(
        requests.post(
            LOCALHOST + "/articles",
            headers={**auth_headers(access_token), "Content-Type": "text/plain"},
            data=_chunked(plain_over),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "bad-request",
        "Request body must be a JSON object",
    )

    log_text = read_server_log()
    for secret in (
        "CHUNKED_BODY_SECRET_MARKER",
        "CHUNKED_LONG_SECRET_",
        "CHUNKED_HEALTH_SECRET_",
    ):
        assert secret not in log_text
    assert "Result: 413 Request Entity Too Large" in log_text
