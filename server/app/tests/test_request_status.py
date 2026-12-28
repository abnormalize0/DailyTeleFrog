"""
Unit-тесты базовых модулей ядра: `app/request_status.py` (фабрики и инварианты
`Status`, `retry_after`, `not_found`), `app/config.py` (`DynamicPath`) и
`app/log.py` (`timer`, `setup_api_logger`).
"""

import inspect
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import TypedDict, cast

import pytest

from app import config, log, request_status
from app.request_status import ErrorType, Status, StatusType

SERVER_ROOT = Path(__file__).resolve().parent.parent.parent


def test_status_factories_and_not_found() -> None:
    ok = Status.ok()
    assert not ok.is_error
    assert ok.error_type is None and ok.msg is None and ok.errors is None
    assert ok.retry_after is None

    errors = [{"pointer": "/title", "detail": "is required"}]
    err = Status.error(ErrorType.InvalidParameters, "Bad", errors=errors)
    assert err.is_error and err.error_type == ErrorType.InvalidParameters
    assert err.msg == "Bad" and err.errors == errors

    root_err = Status.error(
        ErrorType.InvalidParameters,
        "Bad",
        errors=[{"pointer": "", "detail": "request is invalid"}],
    )
    assert root_err.errors == [{"pointer": "", "detail": "request is invalid"}]

    rate = Status.error(ErrorType.TooManyRequests, "Wait", retry_after=60)
    assert rate.retry_after == 60

    nf = request_status.not_found("article with id", 7)
    assert nf.error_type == ErrorType.NotFound
    assert nf.msg == "Cannot find article with id: 7"


@pytest.mark.parametrize("bad_status_type", [True, False, 0, "OK", 1, None])
def test_status_init_rejects_non_status_type(bad_status_type: object) -> None:
    with pytest.raises(TypeError, match="StatusType"):
        Status(cast(StatusType, bad_status_type))


def test_status_error_validates_type_msg_and_retry_after() -> None:
    with pytest.raises(TypeError, match="ErrorType"):
        Status(StatusType.ERROR, msg="Missing")
    with pytest.raises(TypeError, match="ErrorType"):
        Status.error(cast(ErrorType, "not-found"), "Missing")

    for bad_msg in (None, 123):
        with pytest.raises(TypeError, match="msg must be a str"):
            Status.error(ErrorType.NotFound, cast(str, bad_msg))
    for blank in ("", "   ", "\n\t"):
        with pytest.raises(ValueError, match="non-empty"):
            Status.error(ErrorType.NotFound, blank)

    with pytest.raises(ValueError, match="TooManyRequests"):
        Status.error(ErrorType.NotFound, "Missing", retry_after=10)
    for bad_retry in (True, "10", 1.5):
        with pytest.raises(TypeError, match="retry_after"):
            Status.error(
                ErrorType.TooManyRequests, "Wait", retry_after=cast(int, bad_retry)
            )
    for non_pos in (0, -5):
        with pytest.raises(ValueError, match=">= 1"):
            Status.error(ErrorType.TooManyRequests, "Wait", retry_after=non_pos)


@pytest.mark.parametrize(
    "bad_errors",
    [
        "oops",
        None,
        [],
        ["not-a-dict"],
        [{"name": "title", "reason": "is required"}],
        [{"pointer": "/title"}],
        [{"pointer": "/title", "detail": "ok", "extra": 1}],
        [{"pointer": 123, "detail": "is required"}],
        [{"pointer": "/title", "detail": 123}],
        [{"pointer": "title", "detail": "is required"}],
        [{"pointer": "   ", "detail": "is required"}],
        [{"pointer": "/title", "detail": ""}],
        [{"pointer": "/title", "detail": "   "}],
    ],
)
def test_status_invalid_parameters_requires_valid_errors(bad_errors: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        Status.error(
            ErrorType.InvalidParameters,
            "Bad",
            errors=cast(list[dict[str, str]], bad_errors),
        )


def test_status_non_validation_rejects_errors_and_ok_rejects_fields() -> None:
    for error_type in (ErrorType.BadRequest, ErrorType.NotFound):
        with pytest.raises(ValueError, match="InvalidParameters"):
            Status.error(
                error_type,
                "Bad",
                errors=[{"pointer": "/title", "detail": "is required"}],
            )

    class _Fields(TypedDict, total=False):
        error_type: ErrorType | None
        msg: str | None
        errors: list[dict[str, str]] | None
        retry_after: int | None

    cases: list[_Fields] = [
        {"error_type": ErrorType.NotFound},
        {"msg": "ignored"},
        {"errors": []},
        {"retry_after": 1},
    ]
    for kwargs in cases:
        with pytest.raises(ValueError, match="OK status"):
            Status(StatusType.OK, **kwargs)


def test_dynamic_path_and_legacy_config_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path_obj = config.DynamicPath("log", "server_api.log")
    assert path_obj.parts == ("log", "server_api.log")
    monkeypatch.chdir(tmp_path)
    expected = os.path.join(str(tmp_path), "log", "server_api.log")
    assert path_obj.path == expected and config.log_server_api.path == expected
    for legacy in ("db_url", "log_db_api", "db_user", "db_article", "db_comment"):
        assert not hasattr(config, legacy)


def test_log_timer_and_stream_setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    @log.timer(config.log_server_api)
    def sample(article_id: int, verbose: bool = True) -> str:
        """Документация."""
        return f"{article_id}:{verbose}"

    assert sample.__name__ == "sample"
    assert sample.__doc__ == "Документация."
    assert inspect.signature(sample).parameters.keys() == {"article_id", "verbose"}

    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        assert sample(1) == "1:True"
    assert "Processed request in" in caplog.text and "sample" in caplog.text

    @log.timer(config.log_server_api)
    def boom() -> None:
        raise RuntimeError("boom")

    caplog.clear()
    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        pytest.raises(RuntimeError, match="boom"),
    ):
        boom()
    assert "Processed request in" not in caplog.text

    monkeypatch.chdir(tmp_path)
    logger = logging.getLogger(config.log_server_api.path)
    saved_handlers, saved_level = list(logger.handlers), logger.level
    logger.handlers.clear()
    try:
        log.setup_api_logger()
        assert not (tmp_path / "log").exists()
        assert len(logger.handlers) == 1
        handler = logger.handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert not isinstance(handler, logging.FileHandler)
        assert handler.stream is sys.stdout
    finally:
        logger.handlers[:] = saved_handlers
        logger.setLevel(saved_level)


def test_domain_and_db_modules_do_not_import_flask() -> None:
    code = (
        "import sys\n"
        "from app import backend, log, request_status\n"
        "from app.db import article, auth, comment, rows, scheme, user\n"
        "assert 'flask' not in sys.modules\n"
        "assert 'werkzeug' not in sys.modules\n"
        "assert 'app.api' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
