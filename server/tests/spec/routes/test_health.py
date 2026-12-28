"""
E2e-тесты маршрута `GET /health`: 200 OK при рабочей БД, отклонение лишних
параметров/тела и 503 Service Unavailable при недоступной БД.
Спецификация: `REQ-SYS-001`, `REQ-SYS-003`, `REQ-SYS-005`, `decisions/0027`.
"""

import requests

from app.api import api, shared
from app.api.tests.engine_isolation import isolated_shared_engine
from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    check_endpoint_structure,
)

assert api is not None


def test_health_get() -> None:
    # Проверка, что GET /health отклоняет лишние параметры и тело.
    check_endpoint_structure("/health", "get")

    # Проверка, что GET /health при рабочей БД отвечает 200 и {"status": "ok"}.
    answer = requests.get(f"{LOCALHOST}/health", timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer, 200)
    assert answer.headers["Content-Type"].startswith("application/json")
    assert answer.json() == {"status": "ok"}

    # Проверка негативного сценария REQ-SYS-001: при недоступной БД отдаётся 503.
    with (
        isolated_shared_engine("mysql://nobody:nobody@127.0.0.1:1/missing"),
        shared.app.test_client() as client,
    ):
        unavailable = client.get("/health")
    assert unavailable.status_code == 503
    assert unavailable.mimetype == "application/problem+json"
    assert unavailable.get_json() == {
        "type": "/errors/service-unavailable",
        "title": "Service unavailable",
        "status": 503,
        "detail": "Database is unavailable",
    }
