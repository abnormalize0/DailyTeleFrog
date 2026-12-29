"""
Регрессионные тесты изоляции тестовой БД и MySQL-триггеров в фикстурах
`tests/conftest.py` (`in_process_server`, `server`, `fail_write`): гарантированная
очистка строк таблиц и триггеров в `finally:`, включая случай исключения внутри
теста, и сохранение защиты рабочей БД (`assert_safe_test_engine`).
"""

from collections.abc import Generator
import inspect
import os
import subprocess

import pytest
import requests
from sqlalchemy import Engine, func, select, text

import tests.conftest as tests_conftest
from app.db import scheme
from tests.helpers import LOCALHOST, REQUEST_TIMEOUT_S, FailWriteFixture, assert_ok


def _non_empty_table_counts(db_engine: Engine) -> dict[str, int]:
    """Возвращает число строк по всем непустым таблицам тестовой схемы."""
    counts: dict[str, int] = {}
    with db_engine.connect() as conn:
        for table in scheme.Base.metadata.sorted_tables:
            total = int(
                conn.execute(select(func.count()).select_from(table)).scalar_one()
            )
            if total > 0:
                counts[table.name] = total
    return counts


def _list_triggers(db_engine: Engine) -> list[str]:
    """Возвращает отсортированный список MySQL-триггеров текущей тестовой схемы."""
    with db_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS "
                "WHERE TRIGGER_SCHEMA = DATABASE() ORDER BY TRIGGER_NAME"
            )
        ).scalars()
        return [str(name) for name in rows]


def _register_sample_user() -> None:
    """Создаёт пользователя через HTTP POST /users, оставляя закоммиченные строки."""
    response = requests.post(
        LOCALHOST + "/users",
        json={
            "username": "iso_user",
            "nickname": "IsoNick",
            "password": "iso_password_123",
            "email": "iso@test.test",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(response, 201)


def test_in_process_server_cleans_rows_and_triggers_on_exception(
    db_engine: Engine,
    _schema_ready: None,
    request: pytest.FixtureRequest,
) -> None:
    """Фикстура `in_process_server` очищает строки таблиц и MySQL-триггеры
    в `finally:` даже при исключении внутри теста.
    """
    raw_session = inspect.unwrap(tests_conftest._in_process_wsgi_session)
    raw_in_process = inspect.unwrap(tests_conftest.in_process_server)

    wsgi_gen: Generator[None, None, None] = raw_session(db_engine, _schema_ready)
    next(wsgi_gen)
    try:
        server_gen: Generator[None, None, None] = raw_in_process(
            db_engine, _schema_ready, None, request
        )
        next(server_gen)
        _register_sample_user()
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TRIGGER leaked_in_process_trigger "
                    "BEFORE INSERT ON users FOR EACH ROW SET @dtf_iso = 1"
                )
            )
        assert _non_empty_table_counts(db_engine)["users"] == 1
        assert "leaked_in_process_trigger" in _list_triggers(db_engine)

        with pytest.raises(RuntimeError, match="simulated in_process failure"):
            server_gen.throw(RuntimeError("simulated in_process failure"))

        assert _non_empty_table_counts(db_engine) == {}
        assert _list_triggers(db_engine) == []
    finally:
        with pytest.raises(StopIteration):
            next(wsgi_gen)


def test_server_cleans_rows_and_triggers_on_exception(
    db_engine: Engine,
    request: pytest.FixtureRequest,
) -> None:
    """Фикстура `server` (Gunicorn) очищает строки таблиц и MySQL-триггеры
    в `finally:` после остановки процесса даже при исключении внутри теста.
    """
    raw_server = inspect.unwrap(tests_conftest.server)
    server_gen: Generator[subprocess.Popen[bytes], None, None] = raw_server(
        db_engine, request
    )
    process = next(server_gen)
    _register_sample_user()
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TRIGGER leaked_gunicorn_trigger "
                "BEFORE INSERT ON users FOR EACH ROW SET @dtf_iso = 1"
            )
        )
    assert _non_empty_table_counts(db_engine)["users"] == 1
    assert "leaked_gunicorn_trigger" in _list_triggers(db_engine)

    with pytest.raises(RuntimeError, match="simulated gunicorn failure"):
        server_gen.throw(RuntimeError("simulated gunicorn failure"))

    assert process.poll() is not None
    assert _non_empty_table_counts(db_engine) == {}
    assert _list_triggers(db_engine) == []


def test_fail_write_drops_triggers_on_exception(
    db_engine: Engine,
    _schema_ready: None,
) -> None:
    """Фикстура `fail_write` удаляет все созданные триггеры в `finally:` даже
    при запуске без `server`/`in_process_server` и при исключении внутри теста.
    """
    del _schema_ready
    raw_fail_write = inspect.unwrap(tests_conftest.fail_write)
    fw_gen: Generator[FailWriteFixture, None, None] = raw_fail_write(db_engine)
    fw = next(fw_gen)
    fw("INSERT", "article_tags")
    fw("UPDATE", "users")
    assert set(_list_triggers(db_engine)) >= {
        "fail_INSERT_article_tags",
        "fail_UPDATE_users",
    }

    with pytest.raises(RuntimeError, match="simulated fail_write failure"):
        fw_gen.throw(RuntimeError("simulated fail_write failure"))

    assert _list_triggers(db_engine) == []


def test_fail_write_and_truncate_refuse_production_engine(
    db_engine: Engine,
    _schema_ready: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Негативный тест: `_truncate_test_tables` и `fail_write` отказывают до DDL,
    если тестовая БД совпадает с `MVP_DB_URL_PRODUCTION`.
    """
    del _schema_ready
    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", os.environ["MVP_DB_URL_TEST"])

    with pytest.raises(RuntimeError, match="Refusing destructive test DDL"):
        tests_conftest._truncate_test_tables(db_engine)

    raw_fail_write = inspect.unwrap(tests_conftest.fail_write)
    fw_gen: Generator[FailWriteFixture, None, None] = raw_fail_write(db_engine)
    fw = next(fw_gen)
    try:
        with pytest.raises(RuntimeError, match="Refusing destructive test DDL"):
            fw("INSERT", "users")
        assert _list_triggers(db_engine) == []
    finally:
        with pytest.raises(StopIteration):
            next(fw_gen)
