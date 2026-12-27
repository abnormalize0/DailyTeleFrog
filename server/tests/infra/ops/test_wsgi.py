"""
Этот файл служит для хранения unit-тестов WSGI-точки входа (`src/api/wsgi.py`):
настройки `db_url`, CORS, потокового логгера, регистрации маршрутов и обработки
ошибок конфигурации (см. decisions/0023-gunicorn-wsgi-server.md).
"""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
import logging
import os
from types import ModuleType

import pytest
from sqlalchemy import Engine, text

from src import config
from src.api import shared, wsgi
from src.api.tests.engine_isolation import isolated_shared_engine


def _current_engine() -> Engine | None:
    """Читает актуальное значение `shared._engine` без сужения типа в mypy."""
    return shared._engine


@contextmanager
def _isolated_wsgi_state() -> Iterator[ModuleType]:
    """Изолирует глобальное состояние Engine, CORS и логгера на время проверки."""
    saved_cors_after = shared._cors_after_request
    saved_cors = shared.cors
    logger = logging.getLogger(config.log_server_api.path)
    saved_handlers = list(logger.handlers)
    saved_level = logger.level

    with isolated_shared_engine():
        try:
            yield wsgi
        finally:
            shared._cors_after_request = saved_cors_after
            shared.cors = saved_cors
            logger.handlers.clear()
            logger.handlers.extend(saved_handlers)
            logger.setLevel(saved_level)


@pytest.fixture
def wsgi_module() -> Generator[ModuleType, None, None]:
    """Восстанавливает глобальное состояние Engine, CORS и логгера после теста."""
    with _isolated_wsgi_state() as module:
        yield module


def test_create_app_test_mode_initializes_db_cors_and_logger(
    wsgi_module: ModuleType,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`create_app('test')` настраивает БД, CORS, логгер и маршруты без дублей."""
    # Фикстура db_engine гарантирует загрузку и проверку безопасного MVP_DB_URL_TEST
    # на настоящей тестовой MySQL без SQLite-фолбэка (см. decisions/0010-unit-tests.md).
    del db_engine
    monkeypatch.setenv("CORS_ORIGINS", "http://client.test")

    app = wsgi_module.create_app(server_mode="test")
    rules_first = sorted(
        (rule.rule, tuple(sorted(rule.methods or ())))
        for rule in app.url_map.iter_rules()
    )
    # Повторный вызов не должен плодить дублирующие StreamHandler у логгера.
    app_again = wsgi_module.create_app(server_mode="test")
    rules_second = sorted(
        (rule.rule, tuple(sorted(rule.methods or ())))
        for rule in app_again.url_map.iter_rules()
    )

    assert app is shared.app
    assert app_again is shared.app
    assert rules_second == rules_first
    assert _current_engine() is not None

    # Явно открываем соединение к тестовой MySQL, чтобы проверить совместимость
    # параметров Engine (включая connect_timeout) с реальным драйвером БД.
    with shared.get_session() as db_session:
        assert db_session.execute(text("SELECT 1")).scalar_one() == 1

    logger = logging.getLogger(config.log_server_api.path)
    stream_handlers = [
        h for h in logger.handlers if isinstance(h, logging.StreamHandler)
    ]
    assert len(stream_handlers) == 1
    assert logger.level == logging.DEBUG

    client = app.test_client()
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.get_json() == {"status": "ok"}

    allowed = client.get("/openapi.json", headers={"Origin": "http://client.test"})
    assert allowed.status_code == 200
    assert allowed.headers.get("Access-Control-Allow-Origin") == "http://client.test"

    blocked = client.get("/openapi.json", headers={"Origin": "http://evil.test"})
    assert blocked.status_code == 200
    assert "Access-Control-Allow-Origin" not in blocked.headers

    options_allowed = client.options(
        "/users",
        headers={
            "Origin": "http://client.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert options_allowed.status_code == 200
    assert (
        options_allowed.headers.get("Access-Control-Allow-Origin")
        == "http://client.test"
    )

    options_blocked = client.options(
        "/users",
        headers={
            "Origin": "http://evil.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert options_blocked.status_code == 200
    assert "Access-Control-Allow-Origin" not in options_blocked.headers


def test_create_app_empty_cors_origins_is_fail_closed(
    wsgi_module: ModuleType,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При незаданной `CORS_ORIGINS` фабрика держит CORS закрытым (fail-closed)."""
    del db_engine
    monkeypatch.delenv("CORS_ORIGINS", raising=False)

    app = wsgi_module.create_app(server_mode="test")
    rules_first = sorted(
        (rule.rule, tuple(sorted(rule.methods or ())))
        for rule in app.url_map.iter_rules()
    )
    app_again = wsgi_module.create_app(server_mode="test")
    rules_second = sorted(
        (rule.rule, tuple(sorted(rule.methods or ())))
        for rule in app_again.url_map.iter_rules()
    )

    assert app is shared.app
    assert app_again is shared.app
    assert rules_second == rules_first
    assert _current_engine() is not None

    with shared.get_session() as db_session:
        assert db_session.execute(text("SELECT 1")).scalar_one() == 1

    logger = logging.getLogger(config.log_server_api.path)
    stream_handlers = [
        h for h in logger.handlers if isinstance(h, logging.StreamHandler)
    ]
    assert len(stream_handlers) == 1
    assert logger.level == logging.DEBUG

    client = app.test_client()
    response = client.get("/openapi.json", headers={"Origin": "http://client.test"})
    assert response.status_code == 200
    assert "Access-Control-Allow-Origin" not in response.headers

    options_resp = client.options(
        "/users",
        headers={
            "Origin": "http://client.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert options_resp.status_code == 200
    assert "Access-Control-Allow-Origin" not in options_resp.headers


def test_wsgi_fixture_restores_engine_cors_and_logger(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """После выхода из фикстуры восстанавливаются Engine, CORS и настройки логгера."""
    del db_engine
    logger = logging.getLogger(config.log_server_api.path)
    saved_cors_after = shared._cors_after_request
    saved_cors = shared.cors
    saved_handlers = list(logger.handlers)
    saved_level = logger.level
    sentinel_handler = logging.NullHandler()

    with isolated_shared_engine(os.environ["MVP_DB_URL_TEST"]):
        initial_engine = _current_engine()
        assert initial_engine is not None
        try:
            # Намеренно задаём активный CORS-хук независимо от CORS_ORIGINS в env,
            # чтобы проверить восстановление исходного объекта CORS напрямую.
            monkeypatch.delenv("CORS_ORIGINS", raising=False)
            shared.configure_cors("http://initial.test")
            logger.handlers.clear()
            logger.addHandler(sentinel_handler)
            logger.setLevel(logging.WARNING)

            with _isolated_wsgi_state() as module:
                monkeypatch.setenv("CORS_ORIGINS", "http://changed.test")
                module.create_app(server_mode="test")
                module.create_app(server_mode="test")

                assert _current_engine() is not initial_engine
                assert logger.level == logging.DEBUG
                stream_handlers = [
                    h for h in logger.handlers if isinstance(h, logging.StreamHandler)
                ]
                assert len(stream_handlers) == 1
                inner_resp = shared.app.test_client().get(
                    "/openapi.json", headers={"Origin": "http://changed.test"}
                )
                assert (
                    inner_resp.headers.get("Access-Control-Allow-Origin")
                    == "http://changed.test"
                )

            # После завершения контекста все глобальные настройки вернулись к исходным.
            assert _current_engine() is initial_engine
            with shared.get_session() as db_session:
                assert db_session.execute(text("SELECT 1")).scalar_one() == 1
            assert logger.handlers == [sentinel_handler]
            assert logger.level == logging.WARNING

            client = shared.app.test_client()
            restored = client.get(
                "/openapi.json", headers={"Origin": "http://initial.test"}
            )
            assert (
                restored.headers.get("Access-Control-Allow-Origin")
                == "http://initial.test"
            )
            blocked = client.get(
                "/openapi.json", headers={"Origin": "http://changed.test"}
            )
            assert "Access-Control-Allow-Origin" not in blocked.headers
        finally:
            shared._cors_after_request = saved_cors_after
            shared.cors = saved_cors
            logger.handlers.clear()
            logger.handlers.extend(saved_handlers)
            logger.setLevel(saved_level)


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
