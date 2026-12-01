"""
Этот файл служит для хранения общих инфраструктурных декораторов логирования
на сервере (без привязки к Flask и слою `src/api/`).
"""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import ParamSpec, TypeVar

from . import config

_P = ParamSpec("_P")
_R = TypeVar("_R")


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

        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            logger = logging.getLogger(log_file.path)
            start = datetime.now()

            result = func(*args, **kwargs)

            end = datetime.now()
            exec_time = end - start
            exec_time_str = str(exec_time)
            logger.info(f"Processed request in {exec_time_str}: {func_name}")
            return result

        # @app.route регистрирует url по имени wrapper, поэтому копируем имя func.
        wrapper.__name__ = func_name
        return wrapper

    return decorator
