"""
Этот файл служит для хранения unit-тестов src/log.py: декоратора `timer` и
проверки независимости модуля от Flask, Werkzeug и слоя `src/api/`.
"""

import ast
import inspect
import logging
import sys
from pathlib import Path

import pytest

from src import config, log


def test_log_module_does_not_import_flask_or_api() -> None:
    log_path = Path(__file__).resolve().parent.parent / "log.py"
    tree = ast.parse(log_path.read_text(encoding="utf-8"))
    forbidden_roots = {"flask", "werkzeug", "api"}
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported.append(node.module)
            else:
                for alias in node.names:
                    imported.append(alias.name)
    for mod in imported:
        parts = mod.split(".")
        assert not (
            parts[0] in forbidden_roots
            or (len(parts) >= 2 and parts[0] == "src" and parts[1] == "api")
        ), f"src/log.py must not import {mod}"


def test_timer_logs_execution_time(caplog: pytest.LogCaptureFixture) -> None:
    @log.timer(config.log_server_api)
    def sample_handler() -> str:
        return "ok"

    with caplog.at_level(logging.INFO, logger=config.log_server_api.path):
        result = sample_handler()

    assert result == "ok"
    assert "Processed request in" in caplog.text
    assert "sample_handler" in caplog.text


def test_timer_propagates_exception_without_logging_duration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @log.timer(config.log_server_api)
    def failing_handler() -> None:
        raise RuntimeError("boom")

    with (
        caplog.at_level(logging.INFO, logger=config.log_server_api.path),
        pytest.raises(RuntimeError, match="boom"),
    ):
        failing_handler()

    assert "Processed request in" not in caplog.text


def test_timer_keeps_function_name() -> None:
    # Flask регистрирует маршрут по имени функции: если декоратор его потеряет,
    # все методы получат имя wrapper и сервер упадёт на старте.
    def api_example() -> None:
        pass

    timer = log.timer(config.log_server_api)

    assert timer(api_example).__name__ == "api_example"


def test_timer_preserves_metadata_and_signature() -> None:
    def api_example(article_id: int, verbose: bool = True) -> str:
        """Документация обработчика."""
        return f"{article_id}:{verbose}"

    wrapped = log.timer(config.log_server_api)(api_example)

    assert wrapped.__name__ == "api_example"
    assert wrapped.__doc__ == "Документация обработчика."
    assert getattr(wrapped, "__wrapped__", None) is api_example
    assert inspect.signature(wrapped) == inspect.signature(api_example)


def test_start_logging_uses_stream_handler_without_creating_log_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import start

    monkeypatch.chdir(tmp_path)
    logger_name = config.log_server_api.path
    logger = logging.getLogger(logger_name)
    original_handlers = list(logger.handlers)
    original_level = logger.level
    logger.handlers.clear()
    try:
        start.set_up_loggers()
        assert not (tmp_path / "log").exists()
        assert len(logger.handlers) == 1
        handler = logger.handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        assert not isinstance(handler, logging.FileHandler)
        assert handler.stream is sys.stdout
    finally:
        logger.handlers.clear()
        for existing in original_handlers:
            logger.addHandler(existing)
        logger.setLevel(original_level)
