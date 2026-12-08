"""
Проверка готовности подключения к БД для healthcheck-эндпоинта `GET /health`.
"""

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..request_status import ErrorType, Status


def check_connection(session: Session) -> Status:
    """Выполняет лёгкий запрос `SELECT 1`, проверяя доступность MySQL.

    Args:
        session: активная сессия SQLAlchemy.

    Returns:
        `Status.ok()`, если БД отвечает, иначе `Status.error(ServiceUnavailable, ...)`.
    """
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return Status.error(ErrorType.ServiceUnavailable, "Database is unavailable")
    return Status.ok()
