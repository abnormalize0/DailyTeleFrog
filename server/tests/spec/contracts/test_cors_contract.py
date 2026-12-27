"""
Этот файл служит для хранения unit-тестов политики CORS (`src/api/shared.py`):
fail-closed поведения по умолчанию при незаданной `CORS_ORIGINS` и разбора
списка разрешённых origin из переменной окружения.
"""

from collections.abc import Generator
import importlib
import re

from flask import Flask
from flask_cors import CORS
import pytest

from src.api import shared

# Регистрируем все маршруты API на `shared.app`.
importlib.import_module("src.api.api")


@pytest.fixture
def restore_cors() -> Generator[None, None, None]:
    """Сохраняет и восстанавливает глобальное состояние CORS после теста."""
    saved_after = shared._cors_after_request
    saved_cors = shared.cors
    try:
        yield
    finally:
        shared._cors_after_request = saved_after
        shared.cors = saved_cors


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


def test_default_app_cors_is_fail_closed(restore_cors: None) -> None:
    """Без `CORS_ORIGINS` приложение не отдаёт `Access-Control-Allow-Origin`."""
    del restore_cors
    shared.configure_cors(None)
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
    assert preflight_response.status_code in (200, 204)
    assert preflight_response.data == b""
    assert "Access-Control-Allow-Origin" not in preflight_response.headers
    assert "Access-Control-Allow-Headers" not in preflight_response.headers
    assert "Access-Control-Allow-Methods" not in preflight_response.headers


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


def test_options_preflight_works_for_all_routes_without_custom_json(
    restore_cors: None,
) -> None:
    """`OPTIONS` на всех маршрутах отдаёт пустое тело (без legacy JSON) и CORS."""
    del restore_cors
    route_methods: dict[str, set[str]] = {}
    for rule in shared.app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        assert rule.methods is not None
        methods = rule.methods - {"HEAD", "OPTIONS"}
        assert methods, rule.rule
        route_methods.setdefault(rule.rule, set()).update(methods)

    assert route_methods, "Маршруты API должны быть зарегистрированы"

    origin = "http://client.test"
    shared.configure_cors(origin)
    client = shared.app.test_client()
    for rule_path, expected_methods in sorted(route_methods.items()):
        url = re.sub(r"<[^>]+>", "1", rule_path)
        for method in sorted(expected_methods):
            response = client.options(
                url,
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": method,
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            assert response.status_code in (200, 204), (rule_path, method)
            assert response.data == b"", (rule_path, method)
            assert response.headers.get("Access-Control-Allow-Origin") == origin, (
                rule_path,
                method,
                response.headers,
            )
            allowed_methods = {
                item.strip().upper()
                for item in response.headers.get(
                    "Access-Control-Allow-Methods", ""
                ).split(",")
                if item.strip()
            }
            assert method in allowed_methods, (
                rule_path,
                method,
                response.headers,
            )
            allowed_headers = {
                item.strip().lower()
                for item in response.headers.get(
                    "Access-Control-Allow-Headers", ""
                ).split(",")
                if item.strip()
            }
            assert "authorization" in allowed_headers or "*" in allowed_headers, (
                rule_path,
                method,
                response.headers,
            )


def test_options_preflight_disallowed_origin_receives_no_cors_headers(
    restore_cors: None,
) -> None:
    """Посторонний origin не получает CORS-заголовков на `OPTIONS`."""
    del restore_cors
    shared.configure_cors("http://client.test")
    client = shared.app.test_client()

    for disallowed_origin in ("http://evil.test", "http://clientXtest"):
        response = client.options(
            "/users/me",
            headers={
                "Origin": disallowed_origin,
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert response.status_code in (200, 204), disallowed_origin
        assert response.data == b"", disallowed_origin
        assert "Access-Control-Allow-Origin" not in response.headers, response.headers
        assert "Access-Control-Allow-Headers" not in response.headers, response.headers
        assert "Access-Control-Allow-Methods" not in response.headers, response.headers
