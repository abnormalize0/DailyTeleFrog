"""
Unit-тесты идемпотентной инициализации схемы БД (`src/db/init_db.py`).
"""

import os

import pytest
from sqlalchemy import Engine, event, inspect, select
from sqlalchemy.orm import Session

from src.conftest import CommitRows
from src.db import init_db, scheme
from src.tests.db_guard import assert_safe_test_engine, reset_test_schema
from src.tests.helpers import user_row


def test_resolve_db_url_rejects_unknown_mode() -> None:
    # Проверка, что неизвестный режим сразу отклоняется с ValueError.
    with pytest.raises(ValueError, match="Unsupported init_db mode"):
        init_db.resolve_db_url("staging")


def test_resolve_db_url_requires_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    # Проверка, что отсутствие переменной окружения даёт понятную RuntimeError.
    monkeypatch.delenv("MVP_DB_URL_PRODUCTION", raising=False)
    with pytest.raises(RuntimeError, match="MVP_DB_URL_PRODUCTION is not set"):
        init_db.resolve_db_url("production")


def test_init_db_schema_creates_tables_idempotently(db_engine: Engine) -> None:
    # Проверка, что init_db_schema создаёт все таблицы с нуля на пустой БД
    # и повторный запуск не падает. Движок сессионный, поэтому до drop_all
    # проверяем защиту цели, а в finally гарантированно восстанавливаем схему,
    # чтобы сбой init_db_schema не уронил каскадом остальные unit-тесты.
    expected_tables = set(scheme.Base.metadata.tables.keys())
    assert_safe_test_engine(db_engine)
    try:
        scheme.Base.metadata.drop_all(db_engine)
        assert set(inspect(db_engine).get_table_names()) == set()

        init_db.init_db_schema(db_engine)
        assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))

        # Повторный вызов на уже проинициализированной БД идемпотентен.
        init_db.init_db_schema(db_engine)
        assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))
    finally:
        reset_test_schema(db_engine)


def test_init_db_main_runs_in_test_mode(db_engine: Engine) -> None:
    # Проверка CLI-точки входа `main(["--mode", "test"])` с реальной тестовой БД.
    expected_tables = set(scheme.Base.metadata.tables.keys())
    init_db.main(["--mode", "test"])
    assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))


def test_init_db_schema_test_restores_tables_after_failure(db_engine: Engine) -> None:
    # Негативный тест: при сбое init_db_schema после drop_all блок finally
    # обязан восстановить все таблицы сессионного db_engine до следующего теста.
    expected_tables = set(scheme.Base.metadata.tables.keys())
    injected_failure = False

    def _fail_first_create_table(
        _conn: object,
        _cursor: object,
        statement: str,
        *_rest: object,
    ) -> None:
        nonlocal injected_failure
        if not injected_failure and "CREATE TABLE" in statement.upper():
            injected_failure = True
            raise RuntimeError("Injected CREATE TABLE failure")

    event.listen(db_engine, "before_cursor_execute", _fail_first_create_table)
    try:
        with pytest.raises(RuntimeError, match="Injected CREATE TABLE failure"):
            test_init_db_schema_creates_tables_idempotently(db_engine)
        assert injected_failure is True
        assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))
    finally:
        event.remove(db_engine, "before_cursor_execute", _fail_first_create_table)
        if not expected_tables.issubset(set(inspect(db_engine).get_table_names())):
            reset_test_schema(db_engine)


def test_init_db_schema_test_refuses_unsafe_engine_before_drop(
    session: Session,
    db_engine: Engine,
    commit_rows: CommitRows,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Негативный тест: при совпадении цели db_engine с MVP_DB_URL_PRODUCTION
    # тест обязан упасть на assert_safe_test_engine до drop_all и сохранить данные.
    sentinel = "init_db_guard_sentinel"
    commit_rows(user_row(sentinel))
    session.rollback()

    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", os.environ["MVP_DB_URL_TEST"])
    with pytest.raises(RuntimeError, match="Refusing destructive test DDL"):
        test_init_db_schema_creates_tables_idempotently(db_engine)

    with Session(db_engine) as verify_session:
        found = verify_session.scalar(
            select(scheme.User.username).where(scheme.User.username == sentinel)
        )
        assert found == sentinel
