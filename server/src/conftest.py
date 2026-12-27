"""
Этот файл служит для хранения fixtures pytest для unit-тестов в src/: сессии к
настоящей тестовой MySQL и фабрики пользователей. Тесты вызывают функции напрямую,
без сервера и HTTP, а БД подключается, только если тест запросил fixture `session`.
SQLite не подходит: схема использует MEDIUMTEXT, а смысл
проверок дубликатов задаёт правило сравнения строк MySQL (см.
decisions/0010-unit-tests.md).
"""

from collections.abc import Callable, Generator
from pathlib import Path
from typing import Protocol

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from src.db import scheme
from src.tests.db_guard import create_guarded_test_engine, reset_test_schema
from src.tests.helpers import user_row

SERVER_ROOT = Path(__file__).resolve().parent.parent


def pytest_configure(config: pytest.Config) -> None:
    """Регистрирует маркер `internal` (работает и в Docker без pyproject.toml)."""
    config.addinivalue_line(
        "markers",
        "internal: Группа 5 — внутренние unit-тесты реализации в src/**/tests/",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Помечает все внутренние тесты `src/**/tests/` маркером `internal`."""
    for item in items:
        item.add_marker(pytest.mark.internal)


@pytest.fixture(scope="session")
def db_engine() -> Generator[Engine, None, None]:
    """Загружает `server/.env` (без перезаписи уже заданных переменных),
    проверяет безопасность цели, создаёт engine к тестовой БД, один раз на
    прогон пересоздаёт таблицы и освобождает пул соединений при завершении
    сессии pytest.

    Args:
        None

    Yields:
        sqlalchemy.Engine: engine, подключённый к MVP_DB_URL_TEST.
    """
    engine = create_guarded_test_engine(dotenv_path=SERVER_ROOT / ".env")
    try:
        reset_test_schema(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session(db_engine: Engine) -> Generator[Session, None, None]:
    """Даёт сессию, изменения которой исчезают после теста.

    Args:
        db_engine: fixture engine тестовой БД.

    Returns:
        Generator[Session]: сессия SQLAlchemy.
    """
    # Функции src/db только делают flush, а commit остаётся за API-методами, поэтому
    # выход из контекста без commit откатывает всё, что сделал тест. Это намного
    # быстрее, чем пересоздавать таблицы перед каждым тестом, как в tests/spec/routes.
    with Session(db_engine) as session:
        yield session


@pytest.fixture
def add_user(session: Session) -> Callable[[str], str]:
    """Даёт функцию для создания пользователя прямой вставкой строки.

    Args:
        session: fixture сессии.

    Returns:
        Callable[[str], str]: функция (username) -> username.
    """

    def _add_user(username: str) -> str:
        session.add(user_row(username))
        session.flush()
        return username

    return _add_user


class CommitRows(Protocol):
    """Протокол функции вставки произвольного числа ORM-строк в отдельной сессии."""

    def __call__(self, *rows: scheme.Base) -> None: ...


@pytest.fixture
def commit_rows(
    session: Session, db_engine: Engine
) -> Generator[CommitRows, None, None]:
    """Даёт функцию, которая коммитит строки из отдельной транзакции, как параллельный
    запрос. Закоммиченные данные откатить нельзя, поэтому после теста таблицы
    пересоздаются: это дороже отката, зато нужно только тестам на гонки.

    Args:
        session: fixture сессии, её транзакция завершается перед очисткой, иначе
            DROP TABLE ждал бы её бесконечно.
        db_engine: fixture engine тестовой БД.

    Returns:
        Generator[CommitRows, None, None]: функция (*rows).
    """

    def _commit_rows(*rows: scheme.Base) -> None:
        with Session(db_engine) as rival_session:
            rival_session.add_all(rows)
            rival_session.commit()

    yield _commit_rows

    session.rollback()
    reset_test_schema(db_engine)
