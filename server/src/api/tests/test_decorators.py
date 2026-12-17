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
from flask import Flask, Response, g

from src import config
from src import log
from src.api import decorators, shared

SECRET = "secret-value"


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
            path="/auth/login",
            method="POST",
            json={"username": "frog", "password": SECRET},
            headers={"authorization": f"Bearer {SECRET}"},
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
    assert "POST /auth/login" in caplog.text
    assert "body_keys=['password', 'username']" in caplog.text
    assert "frog" not in caplog.text
    assert SECRET not in caplog.text
    assert "issued-token" not in caplog.text


def test_log_request_logs_metadata_actor_location_without_body_or_headers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    large_text = "ARTICLE_MARKER_" + ("x" * 10_000)

    def handler() -> Response:
        g.actor = "alice"
        return Response(
            json.dumps({"article_id": 42}),
            status=201,
            headers={"Location": "/articles/42"},
            mimetype="application/json",
        )

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        Flask(__name__).test_request_context(
            path="/articles",
            method="POST",
            json={"title": "TitleSecret", "body": {"text": large_text}},
            headers={
                "AUTHORIZATION": f"Bearer {SECRET}",
                "X-Custom-Header": "custom-header-value",
            },
        ),
    ):
        response = decorators.log_request(handler)()

    assert response.status_code == 201
    assert "POST /articles" in caplog.text
    assert "actor=alice" in caplog.text
    assert "body_keys=['body', 'title']" in caplog.text
    assert "location=/articles/42" in caplog.text
    assert "ARTICLE_MARKER_" not in caplog.text
    assert "TitleSecret" not in caplog.text
    assert SECRET not in caplog.text
    assert "custom-header-value" not in caplog.text
    assert len(caplog.text) < 1000


def test_log_request_truncates_long_query_and_defaults_to_anonymous(
    caplog: pytest.LogCaptureFixture,
) -> None:
    long_value = ("q" * 600) + "TAIL_MARKER"

    def handler() -> Response:
        return Response(status=200)

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        Flask(__name__).test_request_context(
            path="/articles",
            method="GET",
            query_string={"indexes": "0", "tag": long_value},
        ),
    ):
        response = decorators.log_request(handler)()

    assert response.status_code == 200
    assert "GET /articles" in caplog.text
    assert "actor=anonymous" in caplog.text
    assert "..." in caplog.text
    assert "TAIL_MARKER" not in caplog.text


def test_log_request_handles_non_dict_and_empty_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler() -> Response:
        return Response(status=204)

    app = Flask(__name__)
    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        app.test_request_context(
            path="/items",
            method="POST",
            json=["non-dict-secret"],
        ),
    ):
        assert decorators.log_request(handler)().status_code == 204

    assert "non-dict-secret" not in caplog.text
    assert "<non-dict>" in caplog.text


def test_app_max_content_length_is_20_mb_and_returns_413_problem_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Импорт src.api.api регистрирует все маршруты на shared.app.
    from src.api import api as api_module

    assert api_module.routes is not None

    expected_limit = 20 * 1024 * 1024
    assert shared.app.config["MAX_CONTENT_LENGTH"] == expected_limit

    # Отправляем запрос больше лимита: Werkzeug отклоняет его с 413 до разбора
    # JSON, а handle_http_exception оборачивает в Problem Details.
    client = shared.app.test_client()
    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        response = client.post(
            "/articles",
            data=b"x" * (expected_limit + 1),
            content_type="application/json",
        )
    assert response.status_code == 413
    assert response.mimetype == "application/problem+json"
    problem = response.get_json()
    assert problem["type"] == "about:blank"
    assert problem["status"] == 413
    assert problem["title"]
    assert problem["detail"]
    assert "413 Request Entity Too Large" in caplog.text
    assert "<payload-too-large>" in caplog.text


def test_log_request_hides_non_problem_error_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler() -> Response:
        return Response("wrong request secret", status=400)

    _run_logged_request(caplog, handler)

    assert "400 BAD REQUEST" in caplog.text
    assert "wrong request secret" not in caplog.text


def test_log_request_redacts_problem_detail_and_logs_error_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    leaked_email = "conflict_marker_0129@example.com"

    def handler() -> Response:
        return Response(
            json.dumps(
                {
                    "type": "/errors/conflict",
                    "title": "Resource conflict",
                    "status": 409,
                    "detail": f"User with email {leaked_email} already exists",
                    "errors": [{"pointer": "/email", "detail": leaked_email}],
                }
            ),
            status=409,
            mimetype="application/problem+json",
        )

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        Flask(__name__).test_request_context(
            path="/users",
            method="POST",
            json={"email": leaked_email, "password": SECRET},
        ),
    ):
        response = decorators.log_request(handler)()

    assert response.status_code == 409
    assert leaked_email not in caplog.text
    assert SECRET not in caplog.text
    assert "POST /users" in caplog.text
    assert "409 CONFLICT" in caplog.text
    assert "error_type=/errors/conflict" in caplog.text
    assert "error_title='Resource conflict'" in caplog.text


def test_log_request_handles_broken_problem_json_without_leaking_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler() -> Response:
        return Response(
            "{broken secret_marker_0129",
            status=500,
            mimetype="application/problem+json",
        )

    _run_logged_request(caplog, handler)

    assert "500 INTERNAL SERVER ERROR" in caplog.text
    assert "secret_marker_0129" not in caplog.text
    assert "error_type=" not in caplog.text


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
    assert "400 BAD REQUEST" in caplog.text
    assert "bad" not in caplog.text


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


class _ForbiddenReadStream:
    """Поток-ловушка для проверки, что код не читает тело запроса из WSGI."""

    def read(self, size: int = -1) -> bytes:
        raise AssertionError(f"stream must not be read (size={size})")

    def readline(self, size: int = -1) -> bytes:
        raise AssertionError(f"stream must not be read (size={size})")


def test_oversized_text_plain_returns_413_without_reading_stream(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Проверяет приоритет 413 над 400 при Content-Length > 20 МиБ и text/plain,
    причём поток тела запроса не вычитывается ни декоратором, ни parse_body.
    """
    from werkzeug.exceptions import RequestEntityTooLarge

    from src.api import api as api_module
    from src.api import schemas, validation

    assert api_module.routes is not None
    expected_limit = 20 * 1024 * 1024
    oversized_length = expected_limit + 1

    # Самопроверка ловушки: любое чтение потока действительно роняет тест.
    with pytest.raises(AssertionError, match="stream must not be read"):
        _ForbiddenReadStream().read(1)
    with pytest.raises(AssertionError, match="stream must not be read"):
        _ForbiddenReadStream().readline(1)

    # 1. Полный HTTP-пайплайн приложения: 413 Problem Details и лог без чтения.
    client = shared.app.test_client()
    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        response = client.post(
            "/articles",
            environ_overrides={
                "wsgi.input": _ForbiddenReadStream(),
                "CONTENT_LENGTH": str(oversized_length),
            },
            headers={"Content-Type": "text/plain"},
        )
    assert response.status_code == 413
    assert response.mimetype == "application/problem+json"
    problem = response.get_json()
    assert problem["type"] == "about:blank"
    assert problem["status"] == 413
    assert problem["title"]
    assert problem["detail"]
    assert "413 Request Entity Too Large" in caplog.text
    assert "<payload-too-large>" in caplog.text

    # 2. Прямой вызов parse_body без @log_request тоже соблюдает приоритет 413 > 400.
    with (
        shared.app.test_request_context(
            path="/articles",
            method="POST",
            environ_overrides={
                "wsgi.input": _ForbiddenReadStream(),
                "CONTENT_LENGTH": str(oversized_length),
            },
            headers={"Content-Type": "text/plain"},
        ),
        pytest.raises(RequestEntityTooLarge),
    ):
        validation.parse_body(schemas.ArticlesPostRequest)


def test_chunked_non_json_body_not_read_by_log_request(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Проверяет, что при не-JSON Content-Type и неизвестной длине (chunked)
    `log_request` не вычитывает поток ради маркера в логе, а `parse_body` даёт 400.
    """
    from src.api import schemas, validation

    def handler() -> Response:
        _, err = validation.parse_body(schemas.ArticlesPostRequest)
        assert err is not None
        return err

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context(
            path="/articles",
            method="POST",
            environ_overrides={
                "wsgi.input": _ForbiddenReadStream(),
                "wsgi.input_terminated": True,
            },
            headers={
                "Content-Type": "text/plain",
                "Transfer-Encoding": "chunked",
            },
        ),
    ):
        response = decorators.log_request(handler)()

    assert response.status_code == 400
    assert response.mimetype == "application/problem+json"
    problem = response.get_json()
    assert problem["type"] == "/errors/bad-request"
    assert problem["status"] == 400
    assert problem["detail"] == "Request body must be a JSON object"
    assert "body_bytes=unknown" in caplog.text
    assert "body=<non-json-or-invalid>" in caplog.text
    assert "Result: 400 BAD REQUEST" in caplog.text


def test_log_request_logs_413_raised_inside_handler(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Проверяет, что 413 RequestEntityTooLarge, возникший внутри обработчика
    (например, на chunked-запросе в ручке без parse_body), логирует `Result: 413`.
    """
    from werkzeug.exceptions import RequestEntityTooLarge

    def handler() -> Response:
        raise RequestEntityTooLarge()

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context(path="/articles", method="GET"),
        pytest.raises(RequestEntityTooLarge),
    ):
        decorators.log_request(handler)()

    assert "Result: 413 Request Entity Too Large" in caplog.text
    assert "GET /articles" in caplog.text
