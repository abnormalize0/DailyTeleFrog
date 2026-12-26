"""
Этот файл служит для преобразования доменных статусов ошибок (`Status`, `ErrorType`)
в HTTP-ответы формата Problem Details (RFC 9457).

Отделён от `src/api/shared.py`, потому что `problem_response` используется и в
маршрутах `src/api/`, и в декораторе `src/api/decorators.py::safe_api`: общий модуль
позволяет избежать циклических импортов и не тянуть Flask в `src/request_status.py`
и `src/db/`.
"""

import json

from flask import Response, request
from werkzeug.exceptions import RequestEntityTooLarge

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
