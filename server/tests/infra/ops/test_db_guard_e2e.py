"""
E2E-тесты защиты рабочей БД от разрушительного DDL в `tests/conftest.py`
(фикстуры `db_engine` и `server`).
"""

import inspect
import os
import subprocess
from collections.abc import Callable, Generator

import pytest
from sqlalchemy import Engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import tests.conftest as tests_conftest
from src.db import scheme


def _same_target_with_other_credentials(raw_url: str, secret: str) -> str:
    """Строит URL к тому же серверу и схеме, но под другой учётной записью."""
    parsed = make_url(raw_url)
    return parsed.set(
        username="other_prod_user",
        password=secret,
    ).render_as_string(hide_password=False)


def test_e2e_fixtures_refuse_when_test_matches_production(
    e2e_add_user: Callable[[], tuple[str, str, str, str, str, str]],
    db_engine: Engine,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Обе фикстуры `tests/conftest.py` (`db_engine` и `server`) обязаны
    отказывать до первого DDL при совпадении сервера и схемы с продакшн-URL
    (под одинаковыми и разными учётными записями), не выводя пароли и сохраняя
    контрольную строку в БД.
    """
    sentinel_username, *_ = e2e_add_user()
    test_url = os.environ["MVP_DB_URL_TEST"]
    prod_secret = "super_secret_e2e_prod_password_789"
    other_creds_prod_url = _same_target_with_other_credentials(test_url, prod_secret)

    raw_db_engine = inspect.unwrap(tests_conftest.db_engine)
    raw_server = inspect.unwrap(tests_conftest.server)

    for prod_url in (test_url, other_creds_prod_url):
        monkeypatch.setenv("MVP_DB_URL_PRODUCTION", prod_url)

        engine_gen: Generator[Engine, None, None] = raw_db_engine()
        try:
            with pytest.raises(RuntimeError) as engine_exc:
                next(engine_gen)
            assert prod_secret not in str(engine_exc.value)
        finally:
            engine_gen.close()

        server_gen: Generator[subprocess.Popen[bytes], None, None] = raw_server(
            db_engine, request
        )
        try:
            with pytest.raises(RuntimeError) as server_exc:
                next(server_gen)
            assert prod_secret not in str(server_exc.value)
        finally:
            server_gen.close()

        with Session(db_engine) as verify_session:
            found = verify_session.scalar(
                select(scheme.User.username).where(
                    scheme.User.username == sentinel_username
                )
            )
            assert found == sentinel_username


def test_e2e_db_engine_refuses_non_test_schema_without_production_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Даже при пустой `MVP_DB_URL_PRODUCTION` (конфигурация 0143) фикстура
    `tests/conftest.py::db_engine` обязана отклонять схему без тестового маркера
    до DDL и без вывода пароля.
    """
    parsed = make_url(os.environ["MVP_DB_URL_TEST"])
    test_secret = "super_secret_e2e_test_password_321"
    unsafe_url = parsed.set(
        password=test_secret,
        database="dailytelefrog",
    ).render_as_string(hide_password=False)

    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", "")
    monkeypatch.setenv("MVP_DB_URL_TEST", unsafe_url)
    raw_db_engine = inspect.unwrap(tests_conftest.db_engine)

    engine_gen: Generator[Engine, None, None] = raw_db_engine()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            next(engine_gen)
        assert test_secret not in str(exc_info.value)
    finally:
        engine_gen.close()


def test_e2e_db_engine_refuses_invalid_production_url_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Непарсящаяся `MVP_DB_URL_PRODUCTION` блокирует e2e-фикстуру fail-closed
    без раскрытия пароля.
    """
    bad_secret = "invalid_prod_e2e_secret_654"
    monkeypatch.setenv(
        "MVP_DB_URL_PRODUCTION",
        f"mysql://user:{bad_secret}@host:port/dailytelefrog",
    )
    raw_db_engine = inspect.unwrap(tests_conftest.db_engine)

    engine_gen: Generator[Engine, None, None] = raw_db_engine()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            next(engine_gen)
        assert bad_secret not in str(exc_info.value)
    finally:
        engine_gen.close()


def test_e2e_db_engine_fixture_disposes_pool_on_teardown(db_engine: Engine) -> None:
    """Сессионная фикстура `tests/conftest.py::db_engine` должна быть генератором
    и освобождать пул соединений при завершении сессии pytest.
    """
    del db_engine
    raw_db_engine = inspect.unwrap(tests_conftest.db_engine)
    assert inspect.isgeneratorfunction(raw_db_engine)

    engine_gen: Generator[Engine, None, None] = raw_db_engine()
    created_engine = next(engine_gen)
    original_pool = created_engine.pool
    disposed = False

    def _on_disposed(_engine: Engine) -> None:
        nonlocal disposed
        disposed = True

    event.listen(created_engine, "engine_disposed", _on_disposed)
    try:
        engine_gen.close()
        assert disposed is True
        assert created_engine.pool is not original_pool
    finally:
        event.remove(created_engine, "engine_disposed", _on_disposed)
        if not disposed:
            created_engine.dispose()
