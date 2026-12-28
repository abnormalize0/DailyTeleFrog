"""
Этот файл служит для хранения unit-тестов явной инициализации Engine SQLAlchemy
(`shared.init_db` / `shared.get_session`): fail-fast конфигурации, параметры пула
и отсутствие ленивого создания Engine.
"""

import os
from collections.abc import Generator
from types import ModuleType

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import ArgumentError

from app.api import shared
from app.api.tests.engine_isolation import isolated_shared_engine
from app.conftest import CommitRows


@pytest.fixture
def api_shared() -> Generator[ModuleType, None, None]:
    """Изолирует тесты от глобального Engine и освобождает созданный тестом пул."""
    with isolated_shared_engine():
        yield shared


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


def _current_engine() -> Engine | None:
    """Читает актуальное значение `shared._engine` без сужения типа в mypy."""
    return shared._engine


def test_isolated_shared_engine_restores_none_on_success_and_exception(
    api_shared: ModuleType,
    db_engine: Engine,
) -> None:
    """При исходном `None` изоляция восстанавливает `None` и освобождает временный
    пул как при штатном выходе, так и при исключении.
    """
    del api_shared, db_engine
    test_url = os.environ["MVP_DB_URL_TEST"]
    assert _current_engine() is None

    # Штатный выход: временный пул освобождается, `_engine` возвращается в `None`.
    disposed_ok = False

    def _on_disposed_ok(_engine: Engine) -> None:
        nonlocal disposed_ok
        disposed_ok = True

    with isolated_shared_engine(test_url):
        temp_engine = _current_engine()
        assert temp_engine is not None
        temp_pool = temp_engine.pool
        event.listen(temp_engine, "engine_disposed", _on_disposed_ok)

    try:
        assert _current_engine() is None
        assert disposed_ok is True
        assert temp_engine.pool is not temp_pool
    finally:
        event.remove(temp_engine, "engine_disposed", _on_disposed_ok)

    # Выход по исключению: временный пул тоже освобождается, `_engine` снова `None`.
    disposed_err = False

    def _on_disposed_err(_engine: Engine) -> None:
        nonlocal disposed_err
        disposed_err = True

    failed_engine: Engine | None = None
    failed_pool: object = None
    with pytest.raises(RuntimeError, match="boom"), isolated_shared_engine(test_url):
        failed_engine = _current_engine()
        assert failed_engine is not None
        failed_pool = failed_engine.pool
        event.listen(failed_engine, "engine_disposed", _on_disposed_err)
        raise RuntimeError("boom")

    assert failed_engine is not None
    try:
        assert _current_engine() is None
        assert disposed_err is True
        assert failed_engine.pool is not failed_pool
    finally:
        event.remove(failed_engine, "engine_disposed", _on_disposed_err)


def test_isolated_shared_engine_preserves_existing_engine_and_pool(
    api_shared: ModuleType,
    db_engine: Engine,
) -> None:
    """При существующем `shared._engine` изоляция сохраняет его ссылку и пул
    нетронутыми при успехе и исключении, освобождая только временный Engine.
    """
    del db_engine
    test_url = os.environ["MVP_DB_URL_TEST"]
    api_shared.init_db(test_url)
    initial_engine = _current_engine()
    assert initial_engine is not None
    initial_pool = initial_engine.pool
    disposed_initial = False

    def _on_initial_disposed(_engine: Engine) -> None:
        nonlocal disposed_initial
        disposed_initial = True

    event.listen(initial_engine, "engine_disposed", _on_initial_disposed)
    try:
        # 1. Успешный выход из изолированного блока.
        disposed_temp_ok = False

        def _on_temp_ok_disposed(_engine: Engine) -> None:
            nonlocal disposed_temp_ok
            disposed_temp_ok = True

        with isolated_shared_engine(test_url):
            temp_ok = _current_engine()
            assert temp_ok is not None
            assert temp_ok is not initial_engine
            temp_ok_pool = temp_ok.pool
            event.listen(temp_ok, "engine_disposed", _on_temp_ok_disposed)

        try:
            assert _current_engine() is initial_engine
            assert initial_engine.pool is initial_pool
            assert disposed_initial is False
            assert disposed_temp_ok is True
            assert temp_ok.pool is not temp_ok_pool
        finally:
            event.remove(temp_ok, "engine_disposed", _on_temp_ok_disposed)

        # 2. Исключение внутри изолированного блока.
        disposed_temp_err = False

        def _on_temp_err_disposed(_engine: Engine) -> None:
            nonlocal disposed_temp_err
            disposed_temp_err = True

        temp_err: Engine | None = None
        temp_err_pool: object = None
        with (
            pytest.raises(RuntimeError, match="isolated-failure"),
            isolated_shared_engine(test_url),
        ):
            temp_err = _current_engine()
            assert temp_err is not None
            assert temp_err is not initial_engine
            temp_err_pool = temp_err.pool
            event.listen(temp_err, "engine_disposed", _on_temp_err_disposed)
            raise RuntimeError("isolated-failure")

        assert temp_err is not None
        try:
            assert _current_engine() is initial_engine
            assert initial_engine.pool is initial_pool
            assert disposed_initial is False
            assert disposed_temp_err is True
            assert temp_err.pool is not temp_err_pool
        finally:
            event.remove(temp_err, "engine_disposed", _on_temp_err_disposed)

        # Прежний Engine по-прежнему работоспособен на реальной MySQL.
        with initial_engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        event.remove(initial_engine, "engine_disposed", _on_initial_disposed)


@pytest.mark.parametrize("initial_exists", [False, True])
def test_health_and_serialization_preserve_shared_engine_in_both_orders(
    api_shared: ModuleType,
    db_engine: Engine,
    commit_rows: CommitRows,
    initial_exists: bool,
) -> None:
    """Тесты `test_api_health` и `test_article_serialization` не ломают
    глобальный `shared._engine` (ни при исходном `None`, ни при уже
    инициализированном Engine) и проходят в любом порядке запуска.
    """
    from app.api.tests import test_api_health
    from tests.infra.perf import test_article_serialization

    if not initial_exists:
        # Исходное состояние `None`: обратный порядок
        # (503 -> 200 -> serialization -> 503).
        assert _current_engine() is None
        test_api_health.test_health_route_returns_503_when_db_unavailable(db_engine)
        assert _current_engine() is None
        test_api_health.test_health_route_returns_200_with_live_db(db_engine)
        assert _current_engine() is None
        test_article_serialization.test_post_article_serializes_body_and_preview_once(
            db_engine, commit_rows
        )
        assert _current_engine() is None
        test_api_health.test_health_route_returns_503_when_db_unavailable(db_engine)
        assert _current_engine() is None
        return

    # Исходное состояние — существующий Engine: прямой порядок
    # (200 -> 503 -> serialization -> 200).
    api_shared.init_db(os.environ["MVP_DB_URL_TEST"])
    initial_engine = _current_engine()
    assert initial_engine is not None
    initial_pool = initial_engine.pool
    disposed_initial = False

    def _on_disposed(_engine: Engine) -> None:
        nonlocal disposed_initial
        disposed_initial = True

    event.listen(initial_engine, "engine_disposed", _on_disposed)
    try:
        test_api_health.test_health_route_returns_200_with_live_db(db_engine)
        assert _current_engine() is initial_engine
        assert initial_engine.pool is initial_pool
        assert disposed_initial is False

        test_api_health.test_health_route_returns_503_when_db_unavailable(db_engine)
        assert _current_engine() is initial_engine
        assert initial_engine.pool is initial_pool
        assert disposed_initial is False

        test_article_serialization.test_post_article_serializes_body_and_preview_once(
            db_engine, commit_rows
        )
        assert _current_engine() is initial_engine
        assert initial_engine.pool is initial_pool
        assert disposed_initial is False

        test_api_health.test_health_route_returns_200_with_live_db(db_engine)
        assert _current_engine() is initial_engine
        assert initial_engine.pool is initial_pool
        assert disposed_initial is False
    finally:
        event.remove(initial_engine, "engine_disposed", _on_disposed)
