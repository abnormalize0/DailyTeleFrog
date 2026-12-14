import json
from pathlib import Path

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    check_endpoint_structure,
)

SERVER_ROOT = Path(__file__).resolve().parents[2]
OPENAPI_PATH = SERVER_ROOT / "openapi.json"


def test_openapi_get(server: None) -> None:
    del server
    # Проверка, что GET /openapi.json отклоняет лишние параметры и тело.
    check_endpoint_structure("/openapi.json", "get")

    # Проверка, что GET /openapi.json отдаёт актуальную спецификацию OpenAPI 3.1.
    answer = requests.get(f"{LOCALHOST}/openapi.json", timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer, 200)
    assert answer.headers["Content-Type"].startswith("application/json")
    payload = answer.json()
    assert payload["openapi"] == "3.1.0"
    assert "/articles" in payload["paths"]
    assert "/openapi.json" in payload["paths"]

    committed = OPENAPI_PATH.read_text(encoding="utf-8")
    assert answer.json() == json.loads(committed)
