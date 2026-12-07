"""
Этот файл служит для хранения unit-тестов WSGI-точки входа (`src/api/wsgi.py`):
настройки `db_url`, CORS, потокового логгера, регистрации маршрутов и обработки
ошибок конфигурации (см. decisions/0023-gunicorn-wsgi-server.md).
"""

from collections.abc import Generator
import logging
import os
from types import ModuleType

import pytest
from sqlalchemy import Engine

from src import config
from src.api import shared, wsgi


def _restore_engine(saved_engine: Engine | None) -> None:
    """Возвращает сохранённый Engine и закрывает временный, созданный в тесте."""
    current = shared._engine
    shared._engine = saved_engine
    if current is not None and current is not saved_engine:
        current.dispose()


@pytest.fixture
def wsgi_module() -> Generator[ModuleType, None, None]:
    """Восстанавливает глобальное состояние Engine, CORS и логгера после теста."""
    saved_engine = shared._engine
    saved_cors = os.getenv("CORS_ORIGINS")
    logger = logging.getLogger(config.log_server_api.path)
    saved_handlers = list(logger.handlers)
    saved_level = logger.level
    shared._engine = None

    yield wsgi

    _restore_engine(saved_engine)
    shared.configure_cors(saved_cors)
    logger.handlers.clear()
    logger.handlers.extend(saved_handlers)
    logger.setLevel(saved_level)


def test_create_app_test_mode_initializes_db_cors_and_logger(
    wsgi_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`create_app('test')` настраивает БД, CORS, логгер и маршруты без дублей."""
    monkeypatch.setenv("CORS_ORIGINS", "http://client.test")
    monkeypatch.setenv(
        "MVP_DB_URL_TEST",
        os.getenv("MVP_DB_URL_TEST", "sqlite:///:memory:"),
    )

    app = wsgi_module.create_app(server_mode="test")
    # Повторный вызов не должен плодить дублирующие StreamHandler у логгера.
    app_again = wsgi_module.create_app(server_mode="test")

    assert app is shared.app
    assert app_again is shared.app
    assert shared._engine is not None

    logger = logging.getLogger(config.log_server_api.path)
    stream_handlers = [
        h for h in logger.handlers if isinstance(h, logging.StreamHandler)
    ]
    assert len(stream_handlers) == 1
    assert logger.level == logging.DEBUG

    client = app.test_client()
    allowed = client.get("/openapi.json", headers={"Origin": "http://client.test"})
    assert allowed.status_code == 200
    assert allowed.headers.get("Access-Control-Allow-Origin") == "http://client.test"

    blocked = client.get("/openapi.json", headers={"Origin": "http://evil.test"})
    assert blocked.status_code == 200
    assert "Access-Control-Allow-Origin" not in blocked.headers

    options_resp = client.options("/users")
    assert options_resp.status_code == 200


def test_create_app_empty_cors_origins_is_fail_closed(
    wsgi_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При незаданной `CORS_ORIGINS` фабрика держит CORS закрытым (fail-closed)."""
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.setenv(
        "MVP_DB_URL_TEST",
        os.getenv("MVP_DB_URL_TEST", "sqlite:///:memory:"),
    )

    app = wsgi_module.create_app(server_mode="test")
    response = app.test_client().get(
        "/openapi.json", headers={"Origin": "http://client.test"}
    )
    assert response.status_code == 200
    assert "Access-Control-Allow-Origin" not in response.headers


def test_create_app_missing_test_db_url_raises(
    wsgi_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отсутствующая `MVP_DB_URL_TEST` вызывает немедленный RuntimeError."""
    monkeypatch.delenv("MVP_DB_URL_TEST", raising=False)

    with pytest.raises(RuntimeError, match="MVP_DB_URL_TEST is not set"):
        wsgi_module.create_app(server_mode="test")
    assert shared._engine is None


def test_create_app_missing_production_db_url_raises(
    wsgi_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отсутствующая `MVP_DB_URL_PRODUCTION` вызывает немедленный RuntimeError."""
    monkeypatch.delenv("MVP_DB_URL_PRODUCTION", raising=False)

    with pytest.raises(RuntimeError, match="MVP_DB_URL_PRODUCTION is not set"):
        wsgi_module.create_app()
    assert shared._engine is None


def test_create_app_invalid_server_mode_raises(wsgi_module: ModuleType) -> None:
    """Неподдерживаемый режим запуска отклоняется с ValueError."""
    with pytest.raises(ValueError, match="Unsupported server_mode"):
        wsgi_module.create_app(server_mode="staging")
    assert shared._engine is None
