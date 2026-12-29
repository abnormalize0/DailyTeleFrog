"""
Этот файл служит для преобразования доменных статусов ошибок (`Status`, `ErrorType`)
в HTTP-ответы формата Problem Details (RFC 9457).

Отделён от `app/api/shared.py`, потому что `problem_response` используется и в
маршрутах `app/api/`, и в декораторе `app/api/decorators.py::safe_api`: общий модуль
позволяет избежать циклических импортов и не тянуть Flask в `app/request_status.py`
и `app/db/`.
"""

import json

from flask import Response, g, request
from werkzeug.exceptions import ClientDisconnected, RequestEntityTooLarge

from ..request_status import ErrorType, Status

# Одна таблица для slug, title и HTTP-кода, чтобы код ответа и `type` нельзя
# было рассинхронизировать (см. decisions/0004-rest-api.md и
# decisions/0011-validation-422-and-pointer-detail.md).
ERROR_HTTP_MAP: dict[ErrorType, tuple[str, str, int]] = {
    ErrorType.BadRequest: ("bad-request", "Bad request", 400),
    ErrorType.InvalidParameters: ("validation", "Invalid request parameters", 422),
    ErrorType.InvalidToken: ("invalid-token", "Missing or invalid token", 401),
    ErrorType.InvalidCredentials: ("invalid-credentials", "Invalid credentials", 401),
    ErrorType.Forbidden: ("forbidden", "Forbidden", 403),
    ErrorType.NotFound: ("not-found", "Resource not found", 404),
    ErrorType.Conflict: ("conflict", "Resource conflict", 409),
    ErrorType.TooManyRequests: ("too-many-requests", "Too many requests", 429),
    ErrorType.ServiceUnavailable: ("service-unavailable", "Service unavailable", 503),
    ErrorType.UnexpectedError: ("internal-error", "Internal server error", 500),
}


def problem_details(status: Status) -> dict[str, object]:
    """Собирает тело ответа с ошибкой в формате Problem Details (RFC 9457).

    Args:
        status: `Status` с ошибкой.

    Returns:
        dict с полями type, title, status, detail и, для ошибок валидации,
        errors. `type` относительный: стандарт не требует, чтобы по нему
        открывалась страница, он лишь идентифицирует вид ошибки.
    """
    if status.error_type is None:
        raise ValueError("OK status does not have Problem Details")
    slug, title, http_code = ERROR_HTTP_MAP[status.error_type]
    problem: dict[str, object] = {
        "type": f"/errors/{slug}",
        "title": title,
        "status": http_code,
        "detail": status.msg,
    }
    if status.errors:
        problem["errors"] = status.errors
    return problem


def problem_response(status: Status) -> Response:
    """Строит HTTP-ответ с ошибкой из `Status`.

    Args:
        status: `Status` с ошибкой.

    Returns:
        Flask-`Response` с типом application/problem+json и кодом ошибки.
    """
    body = problem_details(status)
    if status.error_type is None:
        raise ValueError("OK status does not have Problem Details")
    _, _, http_code = ERROR_HTTP_MAP[status.error_type]
    headers = (
        {"Retry-After": str(status.retry_after)}
        if status.retry_after is not None
        else None
    )
    return Response(
        json.dumps(body, allow_nan=False),
        status=http_code,
        mimetype="application/problem+json",
        headers=headers,
    )


# Ключ состояния проверки потокового тела в `flask.g`: кэширует исход
# контрольного чтения за границей `MAX_CONTENT_LENGTH`, чтобы повторные вызовы
# `read_request_data()` в том же запросе (например, из `_summarize_body`, а
# затем из `parse_body` или `unexpected_body_errors`) не читали `wsgi.input`
# повторно после достижения EOF или превышения лимита.
_BODY_LIMIT_STATE_ATTR = "_request_body_limit_state"
_BODY_LIMIT_OK = "ok"
_BODY_LIMIT_EXCEEDED = "exceeded"


def enforce_max_content_length() -> None:
    """Отсекает запрос с `Content-Length > MAX_CONTENT_LENGTH` ошибкой 413.

    Общий хелпер для `decorators.py` и `validation.py`: гарантирует приоритет
    `413 > 400 > 422` для любого `Content-Type` и маршрута до чтения потока
    тела запроса (см. decisions/0011 и decisions/0030).

    Raises:
        RequestEntityTooLarge: если заданы `request.max_content_length` и
            `request.content_length`, и длина тела превышает лимит.
    """
    max_content_length = request.max_content_length
    content_length = request.content_length
    if (
        max_content_length is not None
        and content_length is not None
        and content_length > max_content_length
    ):
        raise RequestEntityTooLarge()


def read_request_data() -> bytes:
    """Читает тело запроса с жёсткой проверкой `MAX_CONTENT_LENGTH` (в т.ч. chunked).

    В Werkzeug `LimitedStream.readall()` завершает чтение ровно на
    `_pos == max_content_length` и не делает контрольного чтения следующего байта,
    поэтому chunked-запрос без `Content-Length` с телом свыше лимита молча
    обрезается без `RequestEntityTooLarge`. При `len(data) == max_content_length`
    на терминированном потоке (`wsgi.input_terminated`) функция выполняет
    контрольное `read(1)` из исходного `wsgi.input`: непустой результат означает
    превышение лимита (`413`), `b""` — точное попадание в границу лимита. При
    `Content-Length > MAX_CONTENT_LENGTH` отсечение происходит до чтения потока
    через `enforce_max_content_length()`.

    Returns:
        Сырые байты тела запроса (длиной `<= max_content_length`, если лимит задан).

    Raises:
        RequestEntityTooLarge: если `Content-Length` или фактическая длина
            потокового тела превышает `request.max_content_length`.
        ClientDisconnected: если исходный `wsgi.input` завершился ошибкой чтения
            при контрольной проверке границы.
    """
    enforce_max_content_length()
    state = getattr(g, _BODY_LIMIT_STATE_ATTR, None)
    if state == _BODY_LIMIT_EXCEEDED:
        raise RequestEntityTooLarge()

    data = request.get_data(cache=True)
    max_content_length = request.max_content_length
    if max_content_length is None or state == _BODY_LIMIT_OK:
        return data

    if len(data) > max_content_length:
        setattr(g, _BODY_LIMIT_STATE_ATTR, _BODY_LIMIT_EXCEEDED)
        raise RequestEntityTooLarge()

    if len(data) == max_content_length and "wsgi.input_terminated" in request.environ:
        raw_stream: object = request.environ.get("wsgi.input")
        read_method = getattr(raw_stream, "read", None)
        if callable(read_method):
            try:
                extra = read_method(1)
            except (OSError, ValueError) as exc:
                raise ClientDisconnected() from exc
            if extra:
                setattr(g, _BODY_LIMIT_STATE_ATTR, _BODY_LIMIT_EXCEEDED)
                raise RequestEntityTooLarge()

    setattr(g, _BODY_LIMIT_STATE_ATTR, _BODY_LIMIT_OK)
    return data
