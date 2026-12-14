import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_ok,
    check_endpoint_structure,
)


def test_health_get(server: None) -> None:
    del server
    # Проверка, что GET /health отклоняет лишние параметры и тело.
    check_endpoint_structure("/health", "get")

    # Проверка, что GET /health при рабочей БД отвечает 200 и {"status": "ok"}.
    answer = requests.get(f"{LOCALHOST}/health", timeout=REQUEST_TIMEOUT_S)
    assert_ok(answer, 200)
    assert answer.headers["Content-Type"].startswith("application/json")
    assert answer.json() == {"status": "ok"}
