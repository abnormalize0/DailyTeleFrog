"""
Этот файл служит для хранения HTTP-декораторов API-маршрутов: компактного
логирования метаданных запросов (`log_request`) без дампа содержимого тела,
заголовков и поля `detail`/`errors` ответов с ошибками
(см. decisions/0030-redact-error-response-logs.md) и перехвата
необработанных исключений (`safe_api`). Вынесен из `app/log.py`, чтобы базовый
модуль логирования не зависел от Flask и слоя `app/api/`.
"""

import functools
import json
import logging
import traceback
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from flask import Response, g, make_response, request
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from .. import config, request_status
from .errors import enforce_max_content_length, problem_response, read_request_data

# Защитные пределы длины фрагментов в логе: гарантируют, что даже аномальный
# запрос (тысячи ключей, длинная query-строка или нестандартные метаданные
# ошибки) не раздует запись лога (см. decisions/0030-redact-error-response-logs.md).
_MAX_QUERY_LOG_LENGTH = 512
_MAX_BODY_LOG_LENGTH = 512
_MAX_BODY_KEYS_LOG = 50
_MAX_ERROR_META_LOG_LENGTH = 256

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _truncate(text: str, limit: int) -> str:
    """Обрезает строку до `limit` символов, добавляя `...` при усечении.

    Args:
        text: исходная строка.
        limit: максимальное число символов до суффикса `...`.

    Returns:
        Исходная или усечённая строка.
    """
    if len(text) <= limit:
        return text
    return text[:limit] + "..."


def _summarize_body() -> str:
    """Собирает компактную сводку тела запроса без его значений.

    Логирует только размер в байтах и список верхнеуровневых ключей JSON-объекта,
    поэтому 16 МБ тело статьи и секретные поля физически не попадают в лог.

    Returns:
        Строка вида `body_bytes=48 body_keys=['password', 'username']` или маркер
        `<empty>` / `<non-dict>` / `<non-json-or-invalid>` / `<too-deeply-nested>`.
    """
    body_bytes = request.content_length
    size_part = (
        f"body_bytes={body_bytes}" if body_bytes is not None else "body_bytes=unknown"
    )
    # Приоритет 413 > 400 > 422 (см. decisions/0011 и decisions/0030):
    # превышение MAX_CONTENT_LENGTH по заголовку Content-Length отсекаем сразу
    # для любого Content-Type и маршрута, не вычитывая поток запроса.
    enforce_max_content_length()

    # Не-JSON тело не читаем ради логирования: при неверном Content-Type
    # (включая chunked без Content-Length) вычитывание потока не требуется.
    if not request.is_json:
        is_empty = body_bytes == 0 or (
            body_bytes is None
            and not request.mimetype
            and not request.headers.get("Transfer-Encoding")
        )
        marker = "<empty>" if is_empty else "<non-json-or-invalid>"
        return f"{size_part} body={marker}"

    # Читаем и проверяем фактический размер потока до разбора JSON, чтобы
    # chunked-запрос свыше MAX_CONTENT_LENGTH гарантированно дал 413 вместо
    # молчаливого усечения в LimitedStream.readall().
    # silent=True: на битом JSON здесь нельзя падать, иначе вместо 400 от
    # parse_body клиент получит 500. На экстремально глубоком JSON `get_json`
    # может поднять RecursionError — не роняем запрос до валидации в parse_body.
    # RequestEntityTooLarge намеренно не глотается, чтобы Flask отдал 413.
    raw_body = read_request_data()
    try:
        body = request.get_json(silent=True)
    except RecursionError:
        return f"{size_part} body=<too-deeply-nested>"

    if body is None:
        raw_empty = body_bytes == 0 or (body_bytes is None and not raw_body)
        marker = "<empty>" if raw_empty else "<non-json-or-invalid>"
        return f"{size_part} body={marker}"

    if isinstance(body, dict):
        keys = sorted(str(key) for key in body)
        if len(keys) > _MAX_BODY_KEYS_LOG:
            extra = len(keys) - _MAX_BODY_KEYS_LOG
            keys_desc = f"body_keys={keys[:_MAX_BODY_KEYS_LOG]!r} (+{extra} more)"
        else:
            keys_desc = f"body_keys={keys!r}"
        return f"{size_part} {_truncate(keys_desc, _MAX_BODY_LOG_LENGTH)}"

    return f"{size_part} body=<non-dict>"


def _summarize_error_response(response: Response) -> str:
    """Возвращает безопасные метаданные ответа с ошибкой без `detail` и `errors`.

    Для RFC 9457 (`application/problem+json`) извлекает только фиксированные
    поля `type` и `title`, исключая `detail`, `errors` и произвольное сырое
    тело, куда могут отражаться значения полей запроса вроде email или username
    (см. decisions/0030-redact-error-response-logs.md).

    Args:
        response: HTTP-ответ со статусом `>= 400`.

    Returns:
        Строка вида `error_type=/errors/conflict error_title='Resource conflict'`
        или пустая строка, если ответ не является корректным Problem Details.
    """
    if response.mimetype != "application/problem+json":
        return ""
    try:
        payload = json.loads(response.get_data(as_text=True))
    except (ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""

    parts: list[str] = []
    error_type = payload.get("type")
    if isinstance(error_type, str) and error_type.strip():
        parts.append(f"error_type={_truncate(error_type, _MAX_ERROR_META_LOG_LENGTH)}")
    error_title = payload.get("title")
    if isinstance(error_title, str) and error_title.strip():
        parts.append(
            f"error_title={_truncate(error_title, _MAX_ERROR_META_LOG_LENGTH)!r}"
        )
    return " ".join(parts)


def log_request(func: Callable[_P, _R]) -> Callable[_P, Response]:
    """Оборачивает func компактным логированием метаданных запроса и результата.

    Значения полей тела и заголовки запроса в лог не пишутся: так исключаются
    многомегабайтные записи и утечка секретов (включая `Authorization` в любом
    регистре).

    Args:
        func: оборачиваемая функция.

    Returns:
        Обёртка над func.
    """
    func_name = str(getattr(func, "__name__", ""))

    # @functools.wraps сохраняет __name__ (для регистрации маршрута во Flask),
    # __doc__, __annotations__ и сигнатуру обработчика.
    @functools.wraps(func)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> Response:
        logger = logging.getLogger(config.log_server_api.path)
        query_raw = request.query_string.decode("utf-8", errors="replace")
        query_part = (
            f" query={_truncate(query_raw, _MAX_QUERY_LOG_LENGTH)}" if query_raw else ""
        )
        try:
            body_summary = _summarize_body()
        except RequestEntityTooLarge:
            size_part = (
                f"body_bytes={request.content_length}"
                if request.content_length is not None
                else "body_bytes=unknown"
            )
            logger.info(
                f"Request {request.method} {request.path} ({func_name}) "
                f"{size_part} body=<payload-too-large>{query_part}"
            )
            logger.info(
                f"Result: 413 Request Entity Too Large "
                f"({request.method} {request.path} actor=anonymous)"
            )
            raise

        logger.info(
            f"Request {request.method} {request.path} ({func_name}) "
            f"{body_summary}{query_part}"
        )
        # Приводим нативный возврат Flask (dict, кортеж со статусом/заголовками)
        # к Response, чтобы логирование ниже работало единообразно, а маршруты
        # не строили Response вручную.
        try:
            result = make_response(func(*args, **kwargs))
        except RequestEntityTooLarge:
            actor = str(getattr(g, "actor", None) or "anonymous")
            logger.info(
                f"Result: 413 Request Entity Too Large "
                f"({request.method} {request.path} actor={actor})"
            )
            raise
        actor = str(getattr(g, "actor", None) or "anonymous")
        location = result.headers.get("Location")
        location_part = f" location={location}" if location else ""
        # Успешные ответы (/auth/login, /auth/refresh) содержат токены, а `detail`
        # и `errors` в ошибках могут отражать поля запроса (email, username и др.),
        # поэтому для >= 400 пишем только фиксированные метаданные Problem Details
        # (см. decisions/0030-redact-error-response-logs.md).
        details = _summarize_error_response(result) if result.status_code >= 400 else ""
        details_part = f" {details}" if details else ""
        logger.info(
            f"Result: {result.status} "
            f"({request.method} {request.path} actor={actor}{location_part})"
            f"{details_part}"
        )
        return result

    return wrapper


def safe_api(func: Callable[_P, _R]) -> Callable[_P, _R | Response]:
    """Оборачивает func перехватом исключений вместо падения запроса.

    Args:
        func: оборачиваемая функция.

    Returns:
        Обёртка над func: при исключении логирует traceback и возвращает
        ответ 500 в формате Problem Details вместо повторного выброса исключения.
    """

    @functools.wraps(func)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R | Response:
        try:
            result = func(*args, **kwargs)
            return result
        except HTTPException:
            # HTTP-исключения Werkzeug (например, 413 RequestEntityTooLarge)
            # должны дойти до handle_http_exception, а не превращаться в 500.
            raise
        except Exception:
            logger = logging.getLogger(config.log_server_api.path)
            logger.error(traceback.format_exc())
            return problem_response(
                request_status.Status.error(
                    request_status.ErrorType.UnexpectedError,
                    "Unexpected error",
                )
            )

    return wrapper
