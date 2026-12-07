"""
Этот файл служит для хранения общих инфраструктурных декораторов логирования
на сервере (без привязки к Flask и слою `src/api/`).
"""

import functools
import logging
import sys
from collections.abc import Callable
from datetime import datetime
from typing import ParamSpec, TypeVar

from . import config

_P = ParamSpec("_P")
_R = TypeVar("_R")


def configure_stream_logger(log_name: str) -> None:
    """Настраивает потоковый логгер (`stdout`) с форматом времени, уровня и сообщения.

    Вывод в поток вместо файла исключает гонки записи между воркерами WSGI и
    передаёт ротацию логов контейнеру/оркестратору. Повторный вызов идемпотентен
    и не добавляет дублирующие хендлеры.

    Args:
        log_name: имя логгера.

    Returns:
        None
    """
    logger = logging.getLogger(log_name)
    logger.setLevel(logging.DEBUG)
    if any(isinstance(handler, logging.StreamHandler) for handler in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)


def setup_api_logger() -> None:
    """Настраивает потоковый логгер API."""
    configure_stream_logger(config.log_server_api.path)


def timer(
    log_file: config.DynamicPath,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Строит декоратор, логирующий время выполнения обернутой функции.

    Args:
        log_file: путь к файлу лога.

    Returns:
        Декоратор для функции.
    """

    def decorator(func: Callable[_P, _R]) -> Callable[_P, _R]:
        func_name = str(getattr(func, "__name__", ""))

        # @functools.wraps сохраняет __name__ (по нему @app.route регистрирует
        # endpoint), __doc__, __annotations__ и сигнатуру оборачиваемой функции.
        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            logger = logging.getLogger(log_file.path)
            start = datetime.now()

            result = func(*args, **kwargs)

            end = datetime.now()
            exec_time = end - start
            exec_time_str = str(exec_time)
            logger.info(f"Processed request in {exec_time_str}: {func_name}")
            return result

        return wrapper

    return decorator
