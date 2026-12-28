"""
Unit-тесты HTTP-маршрута GET /health (`app/api/routes/health.py`).
"""

import os

from sqlalchemy import Engine

from app.api import api, shared
from app.api.tests.engine_isolation import isolated_shared_engine

# Явный импорт `api` гарантирует регистрацию маршрута `/health` на `shared.app`.
assert api is not None


def test_health_route_returns_200_with_live_db(db_engine: Engine) -> None:
    del db_engine
    with (
        isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]),
        shared.app.test_client() as client,
    ):
        response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_health_route_returns_503_when_db_unavailable(db_engine: Engine) -> None:
    del db_engine
    with (
        isolated_shared_engine("mysql://nobody:nobody@127.0.0.1:1/missing"),
        shared.app.test_client() as client,
    ):
        response = client.get("/health")

    assert response.status_code == 503
    assert response.mimetype == "application/problem+json"
    assert response.get_json() == {
        "type": "/errors/service-unavailable",
        "title": "Service unavailable",
        "status": 503,
        "detail": "Database is unavailable",
    }
