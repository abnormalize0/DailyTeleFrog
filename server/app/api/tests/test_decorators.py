"""
Unit-тесты декораторов `app/api/decorators.py` (`@log_request`, `@safe_api`):
редакция секретов и `problem+json` ошибок, защита от вычитывания потока при 413
и chunked не-JSON, сохранение сигнатуры и инвариант порядка декораторов роутов.
"""

import ast
import inspect
import io
import json
import logging
from pathlib import Path

from flask import Response, g, jsonify
import pytest

from app import config, log
from app.api import api as api_module, decorators, schemas, shared, validation
from app.request_status import ErrorType

assert api_module.routes is not None


class _ForbiddenReadStream:
    """Поток-ловушка для проверки, что WSGI-поток не вычитывается."""

    def read(self, size: int = -1) -> bytes:
        raise AssertionError(f"stream must not be read (size={size})")

    def readline(self, size: int = -1) -> bytes:
        raise AssertionError(f"stream must not be read (size={size})")


def test_log_request_redacts_secrets_bodies_and_problem_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @decorators.log_request
    def ok_handler() -> Response:
        g.actor = "alice"
        resp = jsonify({"secret_out": "never_logged"})
        resp.status_code = 201
        resp.headers["Location"] = "/articles/42"
        return resp

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context(
            "/articles?q=" + ("x" * 600) + "TAIL_MARKER",
            method="POST",
            headers={"Authorization": "Bearer secret_tok"},
            json={"password": "p_secret", "title": "t_secret"},
        ),
    ):
        assert ok_handler().status_code == 201

    assert "secret_tok" not in caplog.text and "p_secret" not in caplog.text
    assert "never_logged" not in caplog.text and "TAIL_MARKER" not in caplog.text
    assert "actor=alice" in caplog.text and "location=/articles/42" in caplog.text
    assert "keys=['password', 'title']" in caplog.text

    # Ошибки problem+json логируют только type/title без detail и errors;
    # не-JSON и битые problem+json не утекают и не падают.
    @decorators.log_request
    def problem_handler() -> Response:
        return shared.error_response(ErrorType.Conflict, "email=leak@test.test")

    @decorators.log_request
    def broken_problem_handler() -> Response:
        return Response("{broken-json", status=400, mimetype="application/problem+json")

    @decorators.log_request
    def plain_err_handler() -> tuple[str, int]:
        return "plain-secret-body", 400

    caplog.clear()
    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context("/x", method="POST", data=""),
    ):
        assert problem_handler().status_code == 409
        assert broken_problem_handler().status_code == 400
        plain_resp = plain_err_handler()
        assert isinstance(plain_resp, Response) and plain_resp.status_code == 400

    assert "leak@test.test" not in caplog.text
    assert "plain-secret-body" not in caplog.text
    assert "error_type=/errors/conflict" in caplog.text
    assert "error_title='Resource conflict'" in caplog.text


def test_safe_api_decorator_chain_and_route_order(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @decorators.log_request
    @log.timer(config.log_server_api)
    @decorators.safe_api
    def sample(article_id: int, verbose: bool = True) -> Response:
        """Документация."""
        return jsonify({"id": article_id, "v": verbose})

    assert sample.__name__ == "sample" and sample.__doc__ == "Документация."
    assert inspect.signature(sample).parameters.keys() == {"article_id", "verbose"}

    @decorators.log_request
    @log.timer(config.log_server_api)
    @decorators.safe_api
    def exploding() -> Response:
        raise RuntimeError("boom")

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context("/boom", method="GET"),
    ):
        resp = exploding()
    assert resp.status_code == 500
    assert json.loads(resp.get_data(as_text=True))["detail"] == "Unexpected error"
    assert "Traceback" in caplog.text and "Processed request in" in caplog.text

    # Все api_* хендлеры обязаны ставить safe_api самым внутренним декоратором.
    routes_dir = Path(__file__).resolve().parent.parent / "routes"
    checked = 0
    for route_file in sorted(routes_dir.glob("*.py")):
        if route_file.name == "__init__.py":
            continue
        tree = ast.parse(route_file.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("api_"):
                names = [
                    (
                        d.func.id
                        if isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                        else (
                            f"{d.func.value.id}.{d.func.attr}"
                            if isinstance(d, ast.Call)
                            and isinstance(d.func, ast.Attribute)
                            and isinstance(d.func.value, ast.Name)
                            else (d.id if isinstance(d, ast.Name) else ast.dump(d))
                        )
                    )
                    for d in node.decorator_list
                ]
                assert names == ["app.route", "log_request", "log.timer", "safe_api"]
                checked += 1
    assert checked > 0


def test_max_content_length_413_and_chunked_stream_not_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    oversized = 2 * 1024 * 1024 + 1
    client = shared.app.test_client()
    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        resp_413 = client.post(
            "/articles",
            environ_overrides={
                "wsgi.input": _ForbiddenReadStream(),
                "CONTENT_LENGTH": str(oversized),
            },
            headers={"Content-Type": "text/plain"},
        )
    assert resp_413.status_code == 413
    assert resp_413.mimetype == "application/problem+json"
    assert "<payload-too-large>" in caplog.text

    # Chunked не-JSON на parse_body не вычитывается (decisions/0030) и отдаёт 400.
    def chunked_handler() -> Response:
        _, err = validation.parse_body(schemas.ArticlesPostRequest)
        assert err is not None
        return err

    caplog.clear()
    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        shared.app.test_request_context(
            path="/articles",
            method="POST",
            environ_overrides={
                "wsgi.input": _ForbiddenReadStream(),
                "wsgi.input_terminated": True,
            },
            headers={"Content-Type": "text/plain", "Transfer-Encoding": "chunked"},
        ),
    ):
        resp_400 = decorators.log_request(chunked_handler)()
    assert resp_400.status_code == 400
    assert "body_bytes=unknown" in caplog.text

    # Реальный chunked JSON > 2 МиБ (валидный JSON + пробелы и длинная JSON-строка)
    # через BytesIO + wsgi.input_terminated=True отклоняется 413 с записью в лог.
    valid_json_prefix = (
        b'{"title":"ok","body":[{"type":"text","content":"x"}],'
        b'"preview_text":"preview","tags":["tag"]}'
    )
    valid_json_over = valid_json_prefix + (b" " * (oversized - len(valid_json_prefix)))
    long_str_prefix = b'{"title":"'
    long_str_suffix = b'"}'
    long_str_over = (
        long_str_prefix
        + (b"a" * (oversized - len(long_str_prefix) - len(long_str_suffix)))
        + long_str_suffix
    )
    for payload in (valid_json_over, long_str_over):
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
            resp_chunked_json = client.post(
                "/articles",
                environ_overrides={
                    "wsgi.input": io.BytesIO(payload),
                    "wsgi.input_terminated": True,
                    "CONTENT_LENGTH": "",
                },
                headers={
                    "Content-Type": "application/json",
                    "Transfer-Encoding": "chunked",
                },
            )
        assert resp_chunked_json.status_code == 413
        assert resp_chunked_json.mimetype == "application/problem+json"
        assert resp_chunked_json.get_json()["type"] == "about:blank"
        assert "<payload-too-large>" in caplog.text
        assert "Result: 413 Request Entity Too Large" in caplog.text

    # Реальный chunked > 2 МиБ на маршруте без тела (GET /health с text/plain)
    # проходит _summarize_body без чтения и падает 413 внутри require_no_params,
    # а log_request логирует Result: 413 Request Entity Too Large.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        resp_health_413 = client.get(
            "/health",
            environ_overrides={
                "wsgi.input": io.BytesIO(b"x" * oversized),
                "wsgi.input_terminated": True,
                "CONTENT_LENGTH": "",
            },
            headers={
                "Content-Type": "text/plain",
                "Transfer-Encoding": "chunked",
            },
        )
    assert resp_health_413.status_code == 413
    assert resp_health_413.mimetype == "application/problem+json"
    assert resp_health_413.get_json()["type"] == "about:blank"
    assert "Result: 413 Request Entity Too Large" in caplog.text

    # Ровно 2 МиБ chunked JSON проходит лимит и доходит до парсинга схемы.
    exact_limit = 2 * 1024 * 1024
    exact_payload = valid_json_prefix + (b" " * (exact_limit - len(valid_json_prefix)))
    with shared.app.test_request_context(
        path="/articles",
        method="POST",
        environ_overrides={
            "wsgi.input": io.BytesIO(exact_payload),
            "wsgi.input_terminated": True,
        },
        headers={
            "Content-Type": "application/json",
            "Transfer-Encoding": "chunked",
        },
    ):
        parsed, err = validation.parse_body(schemas.ArticlesPostRequest)
        assert err is None
        assert parsed is not None
        assert parsed.title == "ok"
