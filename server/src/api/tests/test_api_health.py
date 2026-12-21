"""
Unit-тесты HTTP-маршрута GET /health (`src/api/routes/health.py`).
"""

import os

from sqlalchemy import Engine

from src.api import api, shared
from src.api.tests.engine_isolation import isolated_shared_engine

# Явный импорт `api` гарантирует регистрацию маршрута `/health` на `shared.app`.
assert api is not None


def test_health_route_returns_200_with_live_db(db_engine: Engine) -> None:
    del db_engine
    # Проверка, что при рабочей БД GET /health отвечает 200 {"status": "ok"}.
    with (
        isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]),
        shared.app.test_client() as client,
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_health_route_returns_503_when_db_unavailable(db_engine: Engine) -> None:
    del db_engine
    # Проверка негативного сценария: при недоступной БД отдаётся 503 Problem Details.
    with (
        isolated_shared_engine("mysql://nobody:nobody@127.0.0.1:1/missing"),
        shared.app.test_client() as client,
    ):
        response = client.get("/health")

    assert response.status_code == 503
    assert response.mimetype == "application/problem+json"
    body = response.get_json()
    assert body == {
        "type": "/errors/service-unavailable",
        "title": "Service unavailable",
        "status": 503,
        "detail": "Database is unavailable",
    }
