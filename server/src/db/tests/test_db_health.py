"""
Unit-тесты проверки подключения к БД (`src/db/health.py`).
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.db import health
from src.request_status import ErrorType


def test_check_connection_ok(session: Session) -> None:
    # Проверка, что на работающей тестовой MySQL возвращается Status.ok().
    status = health.check_connection(session)
    assert not status.is_error


def test_check_connection_unavailable() -> None:
    # Проверка негативного сценария: при недоступной БД возвращается ServiceUnavailable.
    # Порт 1 на loopback немедленно отклоняет подключение (ECONNREFUSED) без моков.
    broken_engine = create_engine("mysql://nobody:nobody@127.0.0.1:1/missing")
    try:
        with Session(broken_engine) as broken_session:
            status = health.check_connection(broken_session)
    finally:
        broken_engine.dispose()

    assert status.is_error
    assert status.error_type == ErrorType.ServiceUnavailable
    assert status.msg == "Database is unavailable"
