"""
Этот файл служит для хранения общего для всех API-методов: Flask-приложения
`app`, инициализации Engine БД, хелперов авторизации и делегирования разбора
запросов в единый модуль `validation.py` (см. decisions/0020-contract-first-openapi.md).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import os

from flask import Flask, Response, g, request
from flask.json.provider import DefaultJSONProvider
from flask.typing import AfterRequestCallable
from flask_cors import CORS
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from werkzeug.exceptions import HTTPException
from werkzeug.wrappers import Response as WerkzeugResponse

from ..db import auth, rows
from ..request_status import ErrorType
from . import api_info, legacy_schema, text_rules, validation
from .errors import problem_response
from .validation import (
    error_response,
    parse_body,
    parse_query,
    require_no_params,
)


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


# Жёсткий предел размера входящего HTTP-запроса (20 МБ): покрывает максимум
# articles.body (16 МБ) + preview (64 КБ) + метаданные и отсекает гигантские
# запросы до разбора JSON (см. decisions/0022-sensible-request-logging.md).
MAX_CONTENT_LENGTH = 20 * 1024 * 1024

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.json = _StrictJSONProvider(app)
app.after_request(_apply_cors)
# Разрешённые origin берутся из CORS_ORIGINS; пустой список даёт fail-closed.
cors: CORS = configure_cors(os.getenv("CORS_ORIGINS"))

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


_stored_size = text_rules.stored_size
_parse_query_value = validation.parse_query_value


def _check_limits(value: object, element: Mapping[str, object]) -> str | None:
    """Делегирует проверку ограничений поля в единый валидатор `validation.py`."""
    min_len = element.get("min_length")
    max_len = element.get("max_length")
    return text_rules.check_field_limits(
        value,
        element,
        min_len=min_len if isinstance(min_len, int) else None,
        max_len=max_len if isinstance(max_len, int) else None,
    )


def check_structure(
    data: dict[str, object], pattern: Sequence[Mapping[str, object]]
) -> list[dict[str, str]]:
    """Делегирует проверку словаря по legacy-схеме в единый валидатор Pydantic."""
    model_cls = legacy_schema.model_from_pattern(pattern)
    return validation.collect_field_errors(model_cls, data)


def read_body(
    pattern: Sequence[Mapping[str, object]],
) -> tuple[dict[str, object] | None, Response | None]:
    """Читает и валидирует JSON-тело по legacy-схеме через Pydantic."""
    model_cls = legacy_schema.model_from_pattern(pattern)
    parsed, err = parse_body(model_cls)
    if err is not None or parsed is None:
        return None, err
    return parsed.model_dump(exclude_unset=True), None


def read_query(
    pattern: Sequence[Mapping[str, object]],
) -> tuple[dict[str, object] | None, Response | None]:
    """Читает и валидирует query-строку по legacy-схеме через Pydantic."""
    model_cls = legacy_schema.model_from_pattern(pattern)
    parsed, err = parse_query(model_cls)
    if err is not None or parsed is None:
        return None, err
    return parsed.model_dump(exclude_unset=True), None


def fill_default(
    data: dict[str, object], pattern: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    """Дополняет data значениями по умолчанию (для legacy-тестов)."""
    for value in pattern:
        name = str(value["name"])
        if name not in data:
            type_name = str(value["type"])
            data[name] = api_info.type_defaults[type_name]()
    return data


__all__ = [
    "_check_limits",
    "_parse_query_value",
    "_stored_size",
    "app",
    "check_structure",
    "configure_cors",
    "cors",
    "error_response",
    "fill_default",
    "get_bearer_token",
    "get_session",
    "handle_http_exception",
    "init_db",
    "optional_auth",
    "parse_body",
    "parse_cors_origins",
    "parse_query",
    "problem_response",
    "read_body",
    "read_query",
    "require_auth",
    "require_no_params",
]
