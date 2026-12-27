"""
Этот файл служит для хранения e2e-тестов политики CORS: проверка, что
разрешённый в `CORS_ORIGINS` origin получает `Access-Control-Allow-Origin`,
а посторонний origin — нет.
"""

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    assert_preflight_allows,
)

ALLOWED_ORIGIN = "http://client.test"
DISALLOWED_ORIGIN = "http://evil.test"


def test_cors_allowed_origin_receives_header() -> None:
    """Разрешённый origin получает заголовки CORS на GET и preflight."""
    get_response = requests.get(
        f"{LOCALHOST}/openapi.json",
        headers={"Origin": ALLOWED_ORIGIN},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(get_response, 200)
    assert get_response.headers.get("Access-Control-Allow-Origin") == ALLOWED_ORIGIN

    assert_preflight_allows("/users/me", "PATCH", origin=ALLOWED_ORIGIN)


def test_cors_disallowed_origin_receives_no_header() -> None:
    """Посторонний origin не получает CORS-заголовков на GET и preflight."""
    get_response = requests.get(
        f"{LOCALHOST}/openapi.json",
        headers={"Origin": DISALLOWED_ORIGIN},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(get_response, 200)
    assert "Access-Control-Allow-Origin" not in get_response.headers

    preflight_response = requests.options(
        f"{LOCALHOST}/users/me",
        headers={
            "Origin": DISALLOWED_ORIGIN,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert preflight_response.status_code in (200, 204)
    assert preflight_response.content == b""
    assert "Access-Control-Allow-Origin" not in preflight_response.headers
    assert "Access-Control-Allow-Headers" not in preflight_response.headers
    assert "Access-Control-Allow-Methods" not in preflight_response.headers
