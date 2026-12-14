"""
Этот файл служит для хранения unit-тестов явной инициализации Engine SQLAlchemy
(`shared.init_db` / `shared.get_session`): fail-fast конфигурации, параметры пула
и отсутствие ленивого создания Engine.
"""

import os
from collections.abc import Generator
from types import ModuleType

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import ArgumentError

from src.api import shared


@pytest.fixture
def api_shared() -> Generator[ModuleType, None, None]:
    """Изолирует тесты от глобального Engine и освобождает созданный тестом пул."""
    saved = shared._engine
    shared._engine = None
    try:
        yield shared
    finally:
        created: Engine | None = shared._engine
        shared._engine = saved
        if created is not None and created is not saved:
            created.dispose()


def test_get_session_without_init_db_fails(api_shared: ModuleType) -> None:
    with pytest.raises(RuntimeError, match="init_db"):
        api_shared.get_session()
    assert api_shared._engine is None


def test_init_db_sets_pool_options(api_shared: ModuleType, db_engine: Engine) -> None:
    del db_engine
    api_shared.init_db(os.environ["MVP_DB_URL_TEST"])

    engine = api_shared._engine
    assert engine is not None
    assert engine.pool._pre_ping is True
    assert engine.pool._recycle == 3600
    assert engine.dialect._on_connect_isolation_level == "READ COMMITTED"


def test_get_session_reuses_engine_from_init_db(
    api_shared: ModuleType, db_engine: Engine
) -> None:
    del db_engine
    api_shared.init_db(os.environ["MVP_DB_URL_TEST"])
    engine = api_shared._engine

    with api_shared.get_session() as first, api_shared.get_session() as second:
        assert first.get_bind() is engine
        assert second.get_bind() is engine


def test_init_db_rejects_invalid_url(api_shared: ModuleType) -> None:
    with pytest.raises(ArgumentError):
        api_shared.init_db("not-a-url")
    assert api_shared._engine is None


def test_init_db_sets_connect_timeout(
    api_shared: ModuleType, db_engine: Engine
) -> None:
    import inspect

    del db_engine
    api_shared.init_db(os.environ["MVP_DB_URL_TEST"])

    engine = api_shared._engine
    assert engine is not None
    creator = getattr(engine.pool, "_creator", None)
    assert callable(creator)
    cparams = inspect.getclosurevars(creator).nonlocals["cparams"]
    connect_timeout = cparams["connect_timeout"]
    assert connect_timeout == api_shared.DB_CONNECT_TIMEOUT_S
    assert 0 < connect_timeout < 30
