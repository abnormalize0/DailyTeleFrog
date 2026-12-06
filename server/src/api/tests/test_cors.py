"""
Этот файл служит для хранения unit-тестов политики CORS (`src/api/shared.py`):
fail-closed поведения по умолчанию при незаданной `CORS_ORIGINS` и разбора
списка разрешённых origin из переменной окружения.
"""

from flask import Flask
from flask_cors import CORS

from src.api import shared


def test_parse_cors_origins_empty_and_missing() -> None:
    """Пустая или отсутствующая `CORS_ORIGINS` даёт пустой список (fail-closed)."""
    assert shared.parse_cors_origins(None) == []
    assert shared.parse_cors_origins("") == []
    assert shared.parse_cors_origins("   ") == []
    assert shared.parse_cors_origins(" , , ") == []


def test_parse_cors_origins_splits_and_strips() -> None:
    """Origin разделяются запятой, пробелы обрезаются, пустые элементы отбрасываются."""
    raw = " http://client.test , http://localhost:5173, ,https://telefrog.example "
    assert shared.parse_cors_origins(raw) == [
        "http://client.test",
        "http://localhost:5173",
        "https://telefrog.example",
    ]


def test_default_app_cors_is_fail_closed() -> None:
    """Без `CORS_ORIGINS` приложение не отдаёт `Access-Control-Allow-Origin`."""
    client = shared.app.test_client()

    get_response = client.get("/openapi.json", headers={"Origin": "http://evil.test"})
    assert "Access-Control-Allow-Origin" not in get_response.headers

    preflight_response = client.options(
        "/users/me",
        headers={
            "Origin": "http://evil.test",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert "Access-Control-Allow-Origin" not in preflight_response.headers


def test_cors_allows_only_configured_origins() -> None:
    """Разрешённые origin получают заголовок, а посторонний и пустой конфиг — нет."""
    test_app = Flask(__name__)
    CORS(
        test_app,
        origins=shared.parse_cors_origins("http://client.test, http://admin.test"),
    )
    test_app.add_url_rule("/ping", "ping", lambda: "ok")
    client = test_app.test_client()

    for allowed in ("http://client.test", "http://admin.test"):
        response = client.get("/ping", headers={"Origin": allowed})
        assert response.headers.get("Access-Control-Allow-Origin") == allowed

    blocked = client.get("/ping", headers={"Origin": "http://evil.test"})
    assert "Access-Control-Allow-Origin" not in blocked.headers

    # Проверяем, что точка в домене не работает как wildcard регулярного выражения.
    dot_bypass = client.get("/ping", headers={"Origin": "http://clientXtest"})
    assert "Access-Control-Allow-Origin" not in dot_bypass.headers
