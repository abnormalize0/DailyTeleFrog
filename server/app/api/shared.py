"""
Этот файл служит для хранения общего для всех API-методов: Flask-приложения
`app`, инициализации Engine БД, хелперов авторизации и делегирования разбора
запросов в единый модуль `validation.py`
(см. decisions/0025-native-pydantic-and-drop-options-schema.md).
"""

from __future__ import annotations

import json
import os
import re

from flask import Flask, Response, g, request
from flask.json.provider import DefaultJSONProvider
from flask.typing import AfterRequestCallable
from flask_cors import CORS
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from werkzeug.exceptions import HTTPException
from werkzeug.routing import (
    IntegerConverter,
    Map,
    ValidationError as RoutingValidationError,
)
from werkzeug.wrappers import Response as WerkzeugResponse

from ..db import auth, rows
from ..db.scheme.base import INT32_MAX
from ..request_status import ErrorType
from .errors import problem_response
from .validation import (
    error_response,
    parse_body,
    parse_query,
    require_no_params,
    validate_path_text,
)


class _Int32Converter(IntegerConverter):
    """Ограничивает `<int:...>` в URL каноническими ASCII-цифрами и диапазоном
    MySQL 32-bit `INT` (`0..INT32_MAX`).

    Стандартный `IntegerConverter` в Werkzeug использует regex `\\d+` без
    `re.ASCII` и не задаёт `max`, поэтому пропускает не-ASCII цифры
    (`/articles/١`), ведущие нули (`/articles/001`) и числа до 4300 цифр
    (`>= 10**309` → MySQL `ER_ILLEGAL_VALUE_FOR_TYPE (1367)` → `500`).
    """

    # Канонические ASCII-цифры: `0` или `[1-9][0-9]*` без ведущих нулей и
    # не-ASCII цифр (Werkzeug компилирует regex без `re.ASCII`, поэтому `[0-9]`).
    regex = r"(?:0|[1-9][0-9]*)"

    def __init__(
        self,
        map: Map,
        fixed_digits: int = 0,
        min: int | None = None,
        max: int | None = None,
        signed: bool = False,
    ) -> None:
        if not signed and max is None:
            max = INT32_MAX
        super().__init__(
            map,
            fixed_digits=fixed_digits,
            min=min,
            max=max,
            signed=signed,
        )
        if signed:
            # Переопределяем regex для `signed=True`, чтобы запретить `-0`.
            self.regex = r"(?:0|-?[1-9][0-9]*)"
        self._value_re = re.compile(self.regex)

    def to_python(self, value: str) -> int:
        if self._value_re.fullmatch(value) is None:
            raise RoutingValidationError()
        try:
            result = super().to_python(value)
        except ValueError:
            raise RoutingValidationError() from None
        return int(result)


class _StrictJSONProvider(DefaultJSONProvider):
    """Запрещает сериализацию `NaN`/`Infinity` в HTTP-ответах Flask."""

    def dumps(self, obj: object, **kwargs: object) -> str:
        """Сериализует объект в строгий JSON по RFC 8259 (`allow_nan=False`)."""
        kwargs.setdefault("allow_nan", False)
        return super().dumps(obj, **kwargs)


def parse_cors_origins(raw: str | None) -> list[str]:
    """Разбирает список разрешённых CORS origin из строки через запятую.

    При отсутствии или пустом значении возвращает `[]` (fail-closed), чтобы
    случайно не открыть CORS для всех доменов (`*`) в продакшне.

    Args:
        raw: значение переменной окружения `CORS_ORIGINS` или `None`.

    Returns:
        Список непустых origin с обрезанными пробелами.
    """
    if not raw:
        return []
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


_cors_after_request: AfterRequestCallable[Response] | None = None


def _apply_cors(response: Response) -> Response:
    """Применяет актуальную конфигурацию CORS к каждому HTTP-ответу."""
    if _cors_after_request is None:
        return response
    updated = _cors_after_request(response)
    if not isinstance(updated, Response):
        raise TypeError("CORS after_request handler must return a Flask Response")
    return updated


def configure_cors(raw: str | None) -> CORS:
    """Настраивает политику CORS приложения по значению `CORS_ORIGINS`.

    Создаёт обработчик Flask-CORS на изолированном экземпляре `Flask` и
    подменяет делегат `_cors_after_request`, чтобы `create_app()` мог безопасно
    перечитывать `CORS_ORIGINS` без повторной регистрации `app.after_request`
    после первого запроса.

    Args:
        raw: значение переменной окружения `CORS_ORIGINS` или `None`.

    Returns:
        Активный экземпляр `CORS`.
    """
    global _cors_after_request, cors
    origins = parse_cors_origins(raw)
    scratch = Flask(__name__)
    cors = CORS(scratch, origins=origins)
    # Flask-CORS регистрирует единственный синхронный after_request-хук.
    after_funcs = scratch.after_request_funcs[None]
    _cors_after_request = after_funcs[-1]
    return cors


# Жёсткий предел размера входящего HTTP-запроса (2 МиБ): с запасом >2×
# покрывает максимум POST /articles (64 блока × 2048 символов в UTF-8 +
# метаданные) и отсекает гигантские запросы до разбора JSON (см.
# decisions/0030-redact-error-response-logs.md и
# decisions/0032-content-limits-blocks-and-server-preview.md).
MAX_CONTENT_LENGTH = 2 * 1024 * 1024

app = Flask(__name__)
app.url_map.converters["int"] = _Int32Converter
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.json = _StrictJSONProvider(app)
app.after_request(_apply_cors)
# Разрешённые origin берутся из CORS_ORIGINS; пустой список даёт fail-closed.
cors: CORS = configure_cors(os.getenv("CORS_ORIGINS"))

# Таймаут TCP-подключения к MySQL (секунды): строго меньше `--timeout 30`
# Gunicorn, чтобы при недоступном/blackholed хосте БД воркер успевал вернуть
# `503 /errors/service-unavailable` на `GET /health` вместо убийства по SIGKILL.
DB_CONNECT_TIMEOUT_S = 5

# Создаётся явно через init_db() на старте приложения (см. wsgi.create_app).
_engine: Engine | None = None


@app.errorhandler(HTTPException)
def handle_http_exception(error: HTTPException) -> WerkzeugResponse:
    """Отдаёт ошибки Flask (404, 405 и т.д.) в формате Problem Details."""
    response = error.get_response()
    response.data = json.dumps(
        {
            "type": "about:blank",
            "title": error.name,
            "status": error.code,
            "detail": error.description,
        },
        allow_nan=False,
    )
    response.content_type = "application/problem+json"
    return response


def init_db(url: str) -> None:
    """Создаёт общий Engine SQLAlchemy; вызывается один раз на старте приложения.

    Явная инициализация ловит ошибку конфигурации БД при старте и исключает гонку
    создания пула при одновременных первых запросах.

    Нельзя запускать gunicorn с `--preload` без `post_fork`-хука с
    `engine.dispose()`: иначе пул соединений разделится между форкнутыми воркерами.

    Args:
        url: SQLAlchemy DB URL.
    """
    global _engine
    # READ COMMITTED вместо REPEATABLE READ: см. decisions/0009-api-atomicity.md.
    # pre_ping и recycle защищают от соединений, закрытых MySQL по wait_timeout.
    engine = create_engine(
        url,
        isolation_level="READ COMMITTED",
        pool_pre_ping=True,
        pool_recycle=3600,
        connect_args={"connect_timeout": DB_CONNECT_TIMEOUT_S},
    )
    previous, _engine = _engine, engine
    if previous is not None:
        previous.dispose()


def get_session() -> Session:
    """Открывает сессию SQLAlchemy, переиспользуя общий Engine между запросами."""
    if _engine is None:
        raise RuntimeError("Engine is not initialized: call init_db(url) on startup")
    return Session(_engine)


def get_bearer_token() -> str:
    """Достаёт значение токена из заголовка Authorization: Bearer <token>."""
    auth_header = request.headers.get("Authorization", "")
    prefix = "Bearer "
    if not auth_header.startswith(prefix):
        return ""
    return auth_header[len(prefix) :]


def require_auth(
    session: Session, lock_user: bool = False
) -> tuple[str | None, Response | None]:
    """Резолвит access token текущего запроса в username (обязательная авторизация)."""
    token = get_bearer_token()
    status, username = auth.resolve_access_token(session, token)
    if status.is_error or username is None:
        return None, problem_response(status)
    if lock_user:
        rows.lock_user(session, username)
        status, username = auth.resolve_access_token(session, token)
        if status.is_error or username is None:
            return None, problem_response(status)
    # Сохраняем актора в flask.g, чтобы log_request записал, кто выполнил операцию.
    g.actor = username
    return username, None


def optional_auth(session: Session | None) -> tuple[str | None, Response | None]:
    """Резолвит access token текущего запроса в username (опциональная авторизация)."""
    # Отсутствующий заголовок означает анонимный запрос (см. decisions/0003 и 0008).
    # Если заголовок передан, но пуст или имеет неверный формат, возвращаем 401
    # вместо тихого отката к анонимному режиму.
    if "Authorization" not in request.headers:
        return None, None
    token = get_bearer_token()
    if not token:
        return None, error_response(ErrorType.InvalidToken, "Missing or invalid token")
    if session is None:
        raise RuntimeError("Database session is required when token is provided")
    status, username = auth.resolve_access_token(session, token)
    if status.is_error:
        return None, problem_response(status)
    if username is not None:
        g.actor = username
    return username, None


__all__ = [
    "DB_CONNECT_TIMEOUT_S",
    "app",
    "configure_cors",
    "cors",
    "error_response",
    "get_bearer_token",
    "get_session",
    "handle_http_exception",
    "init_db",
    "optional_auth",
    "parse_body",
    "parse_cors_origins",
    "parse_query",
    "problem_response",
    "require_auth",
    "require_no_params",
    "validate_path_text",
]
