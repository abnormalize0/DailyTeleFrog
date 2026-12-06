"""
Этот файл служит для хранения unit-тестов src/api/decorators.py: маскирования
секретов в логе и HTTP-декораторов API-методов. Запросы создаются через
test_request_context: декораторам нужен только контекст Flask, а не работающий
сервер.
"""

import ast
import inspect
import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest
from flask import Flask, Response
from werkzeug.datastructures import Headers

from src import config
from src import log
from src.api import decorators

SECRET = "secret-value"


def test_redact_body_masks_every_sensitive_field() -> None:
    body = {
        "username": "frog",
        "password": SECRET,
        "previous_password": SECRET,
        "new_password": SECRET,
        "refresh_token": SECRET,
    }

    assert decorators._redact_body(body) == {
        "username": "frog",
        "password": "***",
        "previous_password": "***",
        "new_password": "***",
        "refresh_token": "***",
    }


def test_redact_body_keeps_non_dict() -> None:
    assert decorators._redact_body(["password"]) == ["password"]
    assert decorators._redact_body(None) is None


def test_redact_headers() -> None:
    headers = Headers({"Authorization": f"Bearer {SECRET}", "Accept": "*/*"})

    assert decorators._redact_headers(headers) == {
        "Authorization": "***",
        "Accept": "*/*",
    }


def test_redact_headers_without_authorization() -> None:
    assert decorators._redact_headers(Headers({"Accept": "*/*"})) == {"Accept": "*/*"}


def _run_logged_request(
    caplog: pytest.LogCaptureFixture, handler: Callable[[], Response]
) -> Response:
    """Выполняет handler под log_request как запрос с секретами в теле и заголовке.

    Args:
        caplog: fixture pytest, перехватывает записи лога.
        handler: обработчик, который оборачивается в log_request.

    Returns:
        Ответ обработчика.
    """
    # Логгер настраивает start.py, поэтому без сервера его уровень надо задать тут.
    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        Flask(__name__).test_request_context(
            json={"username": "frog", "password": SECRET},
            headers={"Authorization": f"Bearer {SECRET}"},
        ),
    ):
        return decorators.log_request(handler)()


def test_log_request_hides_secrets_and_success_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler() -> Response:
        return Response(json.dumps({"access_token": "issued-token"}), status=200)

    response = _run_logged_request(caplog, handler)

    assert response.status_code == 200
    assert "frog" in caplog.text
    assert SECRET not in caplog.text
    assert "issued-token" not in caplog.text


def test_log_request_writes_error_body(caplog: pytest.LogCaptureFixture) -> None:
    def handler() -> Response:
        return Response("wrong request", status=400)

    _run_logged_request(caplog, handler)

    assert "wrong request" in caplog.text


def test_log_request_survives_broken_json() -> None:
    def handler() -> Response:
        return Response(status=204)

    with Flask(__name__).test_request_context(
        data="{broken", content_type="application/json"
    ):
        assert decorators.log_request(handler)().status_code == 204


def test_log_request_handles_native_flask_returns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = Flask(__name__)

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        app.test_request_context(),
    ):
        dict_response = decorators.log_request(
            lambda: {"access_token": "issued-token"}
        )()
        created_response = decorators.log_request(
            lambda: ({"article_id": 1}, 201, {"Location": "/articles/1"})
        )()
        no_content_response = decorators.log_request(lambda: ("", 204))()
        error_response = decorators.log_request(lambda: ({"detail": "bad"}, 400))()

    assert dict_response.status_code == 200
    assert dict_response.mimetype == "application/json"
    assert dict_response.get_json() == {"access_token": "issued-token"}
    assert "issued-token" not in caplog.text

    assert created_response.status_code == 201
    assert created_response.mimetype == "application/json"
    assert created_response.headers["Location"] == "/articles/1"
    assert '"article_id"' not in caplog.text

    assert no_content_response.status_code == 204
    assert no_content_response.get_data() == b""

    assert error_response.status_code == 400
    assert "bad" in caplog.text


def test_safe_api_passes_result() -> None:
    expected = Response(status=204)

    assert decorators.safe_api(lambda: expected)() is expected


def test_safe_api_turns_exception_into_500(caplog: pytest.LogCaptureFixture) -> None:
    def handler() -> Response:
        raise RuntimeError("internal detail")

    response = decorators.safe_api(handler)()

    assert response.status_code == 500
    assert response.mimetype == "application/problem+json"
    assert json.loads(response.get_data(as_text=True))["detail"] == "Unexpected error"
    # Traceback нужен в логе, а клиент не должен видеть внутренности сервера.
    assert "internal detail" in caplog.text
    assert "internal detail" not in response.get_data(as_text=True)


def test_http_decorators_keep_function_name() -> None:
    # Flask регистрирует маршрут по имени функции: если декоратор его потеряет,
    # все методы получат имя wrapper и сервер упадёт на старте.
    def api_example() -> None:
        pass

    assert decorators.log_request(api_example).__name__ == "api_example"
    assert decorators.safe_api(api_example).__name__ == "api_example"


def test_http_decorators_preserve_metadata_and_signature() -> None:
    def api_example(item_id: int, flag: bool = False) -> str:
        """Документация обработчика."""
        return f"{item_id}:{flag}"

    for decorator in (decorators.log_request, decorators.safe_api):
        wrapped = decorator(api_example)
        assert wrapped.__name__ == "api_example"
        assert wrapped.__doc__ == "Документация обработчика."
        assert getattr(wrapped, "__wrapped__", None) is api_example
        assert inspect.signature(wrapped) == inspect.signature(api_example)


def test_decorator_chain_logs_traceback_duration_and_500_on_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @decorators.log_request
    @log.timer(config.log_server_api)
    @decorators.safe_api
    def failing_handler() -> Response:
        raise RuntimeError("boom-500")

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        Flask(__name__).test_request_context(),
    ):
        response = failing_handler()

    assert response.status_code == 500
    assert response.mimetype == "application/problem+json"
    assert "boom-500" in caplog.text
    assert "Processed request in" in caplog.text
    assert "failing_handler" in caplog.text
    assert "Result: 500 INTERNAL SERVER ERROR" in caplog.text


def _decorator_name(node: ast.expr) -> str:
    """Возвращает короткое имя декоратора из AST-узла.

    Args:
        node: AST-узел декоратора.

    Returns:
        Имя вида `safe_api`, `log_request`, `log.timer`, `app.route`.
    """
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
        return f"{target.value.id}.{target.attr}"
    return ast.dump(target)


def test_all_route_handlers_place_safe_api_innermost() -> None:
    routes_dir = Path(__file__).resolve().parent.parent / "routes"
    route_files = sorted(
        path for path in routes_dir.glob("*.py") if path.name != "__init__.py"
    )
    assert route_files
    checked = 0
    for route_file in route_files:
        tree = ast.parse(route_file.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("api_"):
                names = [_decorator_name(dec) for dec in node.decorator_list]
                assert names == [
                    "app.route",
                    "log_request",
                    "log.timer",
                    "safe_api",
                ], f"{route_file.name}:{node.name} has decorators {names}"
                checked += 1
    assert checked > 0
