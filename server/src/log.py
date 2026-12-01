"""
Этот файл служит для хранения декораторов, которые используются для системы
логгирования на сервере.
"""

import logging
import traceback
from collections.abc import Callable
from datetime import datetime
from typing import ParamSpec, TypeVar

from flask import Response, make_response, request
from werkzeug.datastructures import Headers

from . import config
from . import request_status
from .api.errors import problem_response

# Поля тела запроса и заголовок, которые нельзя писать в лог в открытом виде.
_SENSITIVE_BODY_FIELDS = {
    "password",
    "previous_password",
    "new_password",
    "refresh_token",
}
_REDACTED = "***"


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _redact_body(body: object) -> object:
    """Маскирует чувствительные поля тела запроса перед логированием.

    Args:
        body: тело запроса (dict) или None/что угодно ещё.

    Returns:
        dict с теми же ключами, но значениями "***" у полей из
        _SENSITIVE_BODY_FIELDS; если body не dict, возвращается как есть.
    """
    if not isinstance(body, dict):
        return body
    return {
        key: (_REDACTED if key in _SENSITIVE_BODY_FIELDS else value)
        for key, value in body.items()
    }


def _redact_headers(headers: Headers) -> dict[str, str]:
    """Маскирует заголовок Authorization (токен) перед логированием.

    Args:
        headers: request.headers (Werkzeug Headers).

    Returns:
        dict заголовков с замаскированным Authorization, если он есть.
    """
    redacted = dict(headers)
    if "Authorization" in redacted:
        redacted["Authorization"] = _REDACTED
    return redacted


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

        # timer used in server/api.py
        # @app.route регистрирует url по имени wrapper, поэтому копируем имя func.
        wrapper.__name__ = func_name
        return wrapper

    return decorator


def log_request(func: Callable[_P, _R]) -> Callable[_P, Response]:
    """Оборачивает func логированием тела, заголовков запроса и результата.

    Args:
        func: оборачиваемая функция.

    Returns:
        Обертка над func.
    """
    func_name = str(getattr(func, "__name__", ""))

    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> Response:
        logger = logging.getLogger(config.log_server_api.path)
        logger.info(f"Got request {func_name}")
        # silent=True: на битом JSON здесь нельзя падать, иначе вместо 400 от
        # shared.read_body клиент получит 500 от safe_api.
        body = request.get_json(silent=True)
        logger.info(f"Body: {_redact_body(body) if body is not None else 'Empty'}")
        logger.info(f"Query: {request.args.to_dict(flat=False)}")
        logger.info(f"Headers: {_redact_headers(request.headers)}")
        # Приводим нативный возврат Flask (dict, кортеж со статусом/заголовками)
        # к Response, чтобы логирование ниже работало единообразно, а маршруты
        # не строили Response вручную.
        result = make_response(func(*args, **kwargs))
        # Тело пишем только у ошибок: успешные ответы /auth/login и /auth/refresh
        # содержат токены, которым в логе не место.
        details = result.get_data(as_text=True) if result.status_code >= 400 else ""
        logger.info(f"Result: {result.status} {details}\n\n\n\n")
        return result

    # @app.route регистрирует url по имени wrapper, поэтому копируем имя func.
    wrapper.__name__ = func_name
    return wrapper


def safe_api(func: Callable[_P, _R]) -> Callable[_P, _R | Response]:
    """Оборачивает func перехватом исключений вместо падения запроса.

    Args:
        func: оборачиваемая функция.

    Returns:
        Обертка над func: при исключении логирует traceback и возвращает
        ответ 500 в формате Problem Details вместо повторного выброса исключения.
    """
    func_name = str(getattr(func, "__name__", ""))

    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R | Response:
        try:
            result = func(*args, **kwargs)
            return result
        except Exception:
            logger = logging.getLogger(config.log_server_api.path)
            logger.error(traceback.format_exc())
            return problem_response(
                request_status.Status.error(
                    request_status.ErrorType.UnexpectedError,
                    "Unexpected error",
                )
            )

    wrapper.__name__ = func_name
    return wrapper
