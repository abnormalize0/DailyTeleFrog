"""
Unit-тесты идемпотентной инициализации схемы БД (`src/db/init_db.py`).
"""

import pytest
from sqlalchemy import Engine, inspect

from src.db import init_db, scheme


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
    # и повторный запуск не падает.
    expected_tables = set(scheme.Base.metadata.tables.keys())
    scheme.Base.metadata.drop_all(db_engine)
    assert set(inspect(db_engine).get_table_names()) == set()

    init_db.init_db_schema(db_engine)
    assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))

    # Повторный вызов на уже проинициализированной БД идемпотентен.
    init_db.init_db_schema(db_engine)
    assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))


def test_init_db_main_runs_in_test_mode(db_engine: Engine) -> None:
    # Проверка CLI-точки входа `main(["--mode", "test"])` с реальной тестовой БД.
    expected_tables = set(scheme.Base.metadata.tables.keys())
    init_db.main(["--mode", "test"])
    assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))
