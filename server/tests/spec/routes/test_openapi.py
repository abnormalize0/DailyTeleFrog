"""
E2e-тесты маршрута `GET /openapi.json` и HTTP-политики CORS (разрешённый и
запрещённый Origin на GET и OPTIONS preflight).
Спецификация: `REQ-SYS-002`, `REQ-SYS-006`, `decisions/0025`.
"""

import json
from pathlib import Path

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    assert_preflight_allows,
    check_endpoint_structure,
)

SERVER_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = SERVER_ROOT / "openapi.json"
ALLOWED_ORIGIN = "http://client.test"
DISALLOWED_ORIGIN = "http://evil.test"


def test_openapi_get() -> None:
    # Проверка, что GET /openapi.json отклоняет лишние параметры и тело.
    check_endpoint_structure("/openapi.json", "get")

    # Проверка, что GET /openapi.json отдаёт актуальную спецификацию OpenAPI 3.1.
    answer = requests.get(
        f"{LOCALHOST}/openapi.json",
        headers={"Origin": ALLOWED_ORIGIN},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 200)
    assert answer.headers["Content-Type"].startswith("application/json")
    assert answer.headers.get("Access-Control-Allow-Origin") == ALLOWED_ORIGIN
    payload = answer.json()
    assert payload["openapi"] == "3.1.0"
    assert "/articles" in payload["paths"]
    assert "/openapi.json" in payload["paths"]
    assert payload == json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))

    # Политика CORS (REQ-SYS-006): разрешённый origin проходит preflight,
    # посторонний не получает CORS-заголовков ни на GET, ни на OPTIONS.
    assert_preflight_allows("/users/me", "PATCH", origin=ALLOWED_ORIGIN)

    disallowed_get = requests.get(
        f"{LOCALHOST}/openapi.json",
        headers={"Origin": DISALLOWED_ORIGIN},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(disallowed_get, 200)
    assert "Access-Control-Allow-Origin" not in disallowed_get.headers

    disallowed_preflight = requests.options(
        f"{LOCALHOST}/users/me",
        headers={
            "Origin": DISALLOWED_ORIGIN,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert disallowed_preflight.status_code in (200, 204)
    assert disallowed_preflight.content == b""
    for header in (
        "Access-Control-Allow-Origin",
        "Access-Control-Allow-Headers",
        "Access-Control-Allow-Methods",
    ):
        assert header not in disallowed_preflight.headers
