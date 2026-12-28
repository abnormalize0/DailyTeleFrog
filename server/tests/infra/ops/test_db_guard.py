"""
Unit-тесты защиты рабочей БД от разрушительного DDL в тестовых фикстурах
(`app/conftest.py`, `app/tests/db_guard.py`).
"""

from collections.abc import Generator
import inspect
import os
from pathlib import Path

import pytest
from sqlalchemy import Engine, event, inspect as sa_inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import app.conftest as src_conftest
import tests.conftest as tests_conftest
from app.conftest import CommitRows
from app.db import scheme
from app.tests.db_guard import (
    create_guarded_test_engine,
    is_test_schema_name,
    reset_test_schema,
    validate_test_db_url,
)
from app.tests.helpers import user_row


def _same_target_with_other_credentials(raw_url: str, secret: str) -> str:
    """Строит URL к тому же серверу и схеме, но под другой учётной записью."""
    parsed = make_url(raw_url)
    return parsed.set(
        username="other_prod_user",
        password=secret,
    ).render_as_string(hide_password=False)


def test_unit_db_engine_refuses_when_test_matches_production(
    session: Session,
    db_engine: Engine,
    commit_rows: CommitRows,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Фикстура `app/conftest.py::db_engine` обязана отказывать до любого DDL,
    если тестовый URL указывает на ту же схему и сервер, что и продакшн
    (включая разные учётные записи), не раскрывая пароли и сохраняя строки.
    """
    sentinel = "guard_sentinel"
    commit_rows(user_row(sentinel))
    session.rollback()

    test_url = os.environ["MVP_DB_URL_TEST"]
    prod_secret = "super_secret_prod_password_123"
    other_creds_prod_url = _same_target_with_other_credentials(test_url, prod_secret)
    raw_db_engine = inspect.unwrap(src_conftest.db_engine)

    for prod_url in (test_url, other_creds_prod_url):
        monkeypatch.setenv("MVP_DB_URL_PRODUCTION", prod_url)
        engine_gen: Generator[Engine, None, None] = raw_db_engine()
        try:
            with pytest.raises(RuntimeError) as exc_info:
                next(engine_gen)
            assert prod_secret not in str(exc_info.value)
        finally:
            engine_gen.close()

        with Session(db_engine) as verify_session:
            found = verify_session.scalar(
                select(scheme.User.username).where(scheme.User.username == sentinel)
            )
            assert found == sentinel


def test_unit_db_engine_refuses_non_test_schema_without_production_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Даже при пустой `MVP_DB_URL_PRODUCTION` (конфигурация 0143) фикстура
    `app/conftest.py::db_engine` обязана отклонять схему без тестового маркера
    до попытки DDL и без вывода пароля.
    """
    parsed = make_url(os.environ["MVP_DB_URL_TEST"])
    test_secret = "super_secret_test_password_456"
    unsafe_url = parsed.set(
        password=test_secret,
        database="dailytelefrog",
    ).render_as_string(hide_password=False)

    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", "")
    monkeypatch.setenv("MVP_DB_URL_TEST", unsafe_url)
    raw_db_engine = inspect.unwrap(src_conftest.db_engine)

    engine_gen: Generator[Engine, None, None] = raw_db_engine()
    try:
        with pytest.raises(RuntimeError) as exc_info:
            next(engine_gen)
        assert test_secret not in str(exc_info.value)
    finally:
        engine_gen.close()


def test_reset_test_schema_refuses_matching_prod_and_preserves_row(
    session: Session,
    db_engine: Engine,
    commit_rows: CommitRows,
) -> None:
    """`reset_test_schema` (используется в `commit_rows` и `server`) отказывает
    до `drop_all` при совпадении цели с `MVP_DB_URL_PRODUCTION` и сохраняет строку.
    """
    sentinel = "reset_sentinel"
    commit_rows(user_row(sentinel))
    session.rollback()

    prod_secret = "reset_secret_pw_999"
    prod_url = _same_target_with_other_credentials(
        os.environ["MVP_DB_URL_TEST"], prod_secret
    )
    with pytest.raises(RuntimeError) as exc_info:
        reset_test_schema(db_engine, env={"MVP_DB_URL_PRODUCTION": prod_url})
    assert prod_secret not in str(exc_info.value)

    with Session(db_engine) as verify_session:
        found = verify_session.scalar(
            select(scheme.User.username).where(scheme.User.username == sentinel)
        )
        assert found == sentinel


def test_reset_test_schema_allows_repeated_runs_without_prod_url(
    db_engine: Engine,
) -> None:
    """Повторный запуск `reset_test_schema` на отдельной тестовой схеме
    успешно пересоздаёт таблицы даже при отсутствии `MVP_DB_URL_PRODUCTION`.
    """
    expected_tables = set(scheme.Base.metadata.tables.keys())
    reset_test_schema(db_engine, env={})
    assert expected_tables.issubset(set(sa_inspect(db_engine).get_table_names()))
    reset_test_schema(db_engine, env={})
    assert expected_tables.issubset(set(sa_inspect(db_engine).get_table_names()))


@pytest.mark.parametrize(
    "schema",
    [
        "test",
        "TEST",
        "dailytelefrog_test",
        "test_dailytelefrog",
        "dtf-test",
        "test-dtf",
        "dailytelefrog_test_2",
    ],
)
def test_is_test_schema_name_accepts_test_markers(schema: str) -> None:
    """Имена с явным маркером `test` допускаются для тестовых прогонов."""
    assert is_test_schema_name(schema) is True


@pytest.mark.parametrize(
    "schema",
    [
        "",
        "dailytelefrog",
        "prod",
        "mysql",
        "information_schema",
        "performance_schema",
        "sys",
        "contest",
        "latest",
        "testing",
        "dailytelefrog_test ",
        " test",
        "test/extra",
    ],
)
def test_is_test_schema_name_rejects_non_test_schemas(schema: str) -> None:
    """Рабочие, системные и случайные имена без отдельного токена `test` отклоняются."""
    assert is_test_schema_name(schema) is False


@pytest.mark.parametrize(
    ("test_url", "prod_url"),
    [
        (
            "mysql://u1:t_secret@127.0.0.1:3306/dailytelefrog_test",
            "mysql://u1:p_secret@127.0.0.1:3306/dailytelefrog_test",
        ),
        (
            "mysql://test_u:t_secret@127.0.0.1:3306/dailytelefrog_test",
            "mysql://prod_u:p_secret@127.0.0.1:3306/dailytelefrog_test",
        ),
        (
            "mysql://test_u:t_secret@localhost/dailytelefrog_test",
            "mysql://prod_u:p_secret@127.0.0.1:3306/dailytelefrog_test",
        ),
        (
            "mysql://test_u:t_secret@[::1]:3306/dailytelefrog_test",
            "mysql://prod_u:p_secret@127.0.0.1:3306/dailytelefrog_test",
        ),
        (
            "mysql://test_u:t_secret@0.0.0.0:3306/dailytelefrog_test",
            "mysql://prod_u:p_secret@localhost:3306/dailytelefrog_test",
        ),
        (
            "mysql+mysqldb://test_u:t_secret@db-test./DailyTeleFrog_Test?charset=utf8mb4",
            "mysql://prod_u:p_secret@db-test:3306/dailytelefrog_test",
        ),
        (
            "mysql://test_u:t_secret@localhost:3307/dailytelefrog_test?unix_socket=/tmp/my.sock",
            "mysql://prod_u:p_secret@localhost:3306/dailytelefrog_test?unix_socket=/tmp/my.sock",
        ),
    ],
)
def test_validate_test_db_url_blocks_same_server_and_schema_variants(
    test_url: str,
    prod_url: str,
) -> None:
    """Сверка с `MVP_DB_URL_PRODUCTION` ловит совпадение сервера и схемы
    независимо от учётных данных, драйвера, регистра, порта 3306 и алиасов хоста.
    """
    with pytest.raises(RuntimeError) as exc_info:
        validate_test_db_url(test_url, env={"MVP_DB_URL_PRODUCTION": prod_url})
    msg = str(exc_info.value)
    assert "t_secret" not in msg
    assert "p_secret" not in msg


@pytest.mark.parametrize(
    ("test_url", "env", "secret"),
    [
        ("", {}, "unused"),
        ("mysql://u:bad_secret@host:notaport/dailytelefrog_test", {}, "bad_secret"),
        ("sqlite:///:memory:", {}, "unused"),
        ("postgresql://u:pg_secret@127.0.0.1:5432/dailytelefrog_test", {}, "pg_secret"),
        ("mysql://u:noschema_secret@127.0.0.1:3306/", {}, "noschema_secret"),
        (
            "mysql://u:prod_schema_secret@127.0.0.1:3306/dailytelefrog",
            {},
            "prod_schema_secret",
        ),
        (
            "mysql://u:test_pw@127.0.0.1:3306/dailytelefrog_test",
            {"MVP_DB_URL_PRODUCTION": "mysql://u:bad_prod_secret@host:port/db"},
            "bad_prod_secret",
        ),
        (
            "mysql://u:test_pw@127.0.0.1:3306/dailytelefrog_test",
            {"MVP_DB_URL_PRODUCTION": "mysql://u:empty_prod_secret@127.0.0.1:3306/"},
            "empty_prod_secret",
        ),
    ],
)
def test_validate_test_db_url_fail_closed_on_invalid_config(
    test_url: str,
    env: dict[str, str],
    secret: str,
) -> None:
    """Любая некорректная конфигурация (пустая/битая строка, не-MySQL,
    отсутствие схемы, непарсящийся prod URL) блокируется fail-closed без
    раскрытия паролей.
    """
    with pytest.raises(RuntimeError) as exc_info:
        validate_test_db_url(test_url, env=env)
    assert secret not in str(exc_info.value)


@pytest.mark.parametrize(
    ("test_url", "env"),
    [
        (
            "mysql://u:p@127.0.0.1:3306/dailytelefrog_test",
            {"MVP_DB_URL_PRODUCTION": "mysql://u:p@127.0.0.1:3306/dailytelefrog"},
        ),
        (
            "mysql://u:p@127.0.0.1:3307/dailytelefrog_test",
            {"MVP_DB_URL_PRODUCTION": "mysql://u:p@127.0.0.1:3306/dailytelefrog_test"},
        ),
        (
            "mysql://u:p@db-test:3306/dailytelefrog_test",
            {"MVP_DB_URL_PRODUCTION": "mysql://u:p@db:3306/dailytelefrog"},
        ),
        (
            "mysql://u:p@db-test:3306/dailytelefrog_test",
            {},
        ),
        (
            "mysql://u:p@127.0.0.1:3306/test",
            {"MVP_DB_URL_PRODUCTION": ""},
        ),
    ],
)
def test_validate_test_db_url_allows_separated_targets(
    test_url: str,
    env: dict[str, str],
) -> None:
    """Разделённые схемы/серверы (локально и в Docker, с prod URL и без него)
    проходят проверку.
    """
    parsed = validate_test_db_url(test_url, env=env)
    assert parsed.database is not None


def test_create_guarded_test_engine_loads_prod_url_from_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Если локально экспортирован только `MVP_DB_URL_TEST`, функция
    `create_guarded_test_engine` читает `MVP_DB_URL_PRODUCTION` из `.env`
    без изменения `os.environ` и блокирует совпадение до подключения к БД.
    """
    test_url = os.environ["MVP_DB_URL_TEST"]
    prod_secret = "dotenv_prod_secret_888"
    prod_url = _same_target_with_other_credentials(test_url, prod_secret)
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        f"MVP_DB_URL_PRODUCTION={prod_url}\n",
        encoding="utf-8",
    )

    monkeypatch.delenv("MVP_DB_URL_PRODUCTION", raising=False)
    monkeypatch.setenv("MVP_DB_URL_TEST", test_url)

    with pytest.raises(RuntimeError) as exc_info:
        create_guarded_test_engine(dotenv_path=dotenv_file)
    assert prod_secret not in str(exc_info.value)
    assert "MVP_DB_URL_PRODUCTION" not in os.environ


def test_unit_db_engine_fixture_disposes_pool_on_teardown(db_engine: Engine) -> None:
    """Сессионная фикстура `app/conftest.py::db_engine` должна быть генератором
    и освобождать пул соединений при завершении сессии pytest.
    """
    del db_engine
    raw_db_engine = inspect.unwrap(src_conftest.db_engine)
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


def test_e2e_fixtures_refuse_unsafe_targets_and_dispose_pool(
    db_engine: Engine,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Фикстуры `tests/conftest.py` (`db_engine` и `server`) отказывают до DDL
    при совпадении с prod URL (в т.ч. под другими реквизитами), non-test схеме
    без prod URL и невалидном `MVP_DB_URL_PRODUCTION`, не раскрывая пароли и
    сохраняя контрольную строку в БД; пул освобождается при teardown.
    """
    sentinel_username = "e2e_guard_sentinel"
    with Session(db_engine) as seed:
        if seed.get(scheme.User, sentinel_username) is None:
            seed.add(user_row(sentinel_username))
            seed.commit()

    test_url = os.environ["MVP_DB_URL_TEST"]
    prod_secret = "super_secret_e2e_prod_password_789"
    other_creds = _same_target_with_other_credentials(test_url, prod_secret)
    raw_db_engine = inspect.unwrap(tests_conftest.db_engine)
    raw_server = inspect.unwrap(tests_conftest.server)

    for prod_url in (test_url, other_creds):
        monkeypatch.setenv("MVP_DB_URL_PRODUCTION", prod_url)
        for gen in (raw_db_engine(), raw_server(db_engine, request)):
            try:
                with pytest.raises(RuntimeError) as exc_info:
                    next(gen)
                assert prod_secret not in str(exc_info.value)
            finally:
                gen.close()
        with Session(db_engine) as verify:
            assert (
                verify.scalar(
                    select(scheme.User.username).where(
                        scheme.User.username == sentinel_username
                    )
                )
                == sentinel_username
            )

    # Невалидный prod URL и non-test схема без prod URL блокируются fail-closed.
    bad_secret = "invalid_prod_e2e_secret_654"
    monkeypatch.setenv(
        "MVP_DB_URL_PRODUCTION", f"mysql://user:{bad_secret}@host:port/dailytelefrog"
    )
    gen_bad: Generator[Engine, None, None] = raw_db_engine()
    try:
        with pytest.raises(RuntimeError) as exc_bad:
            next(gen_bad)
        assert bad_secret not in str(exc_bad.value)
    finally:
        gen_bad.close()

    parsed = make_url(test_url)
    test_secret = "super_secret_e2e_test_password_321"
    unsafe_url = parsed.set(
        password=test_secret, database="dailytelefrog"
    ).render_as_string(hide_password=False)
    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", "")
    monkeypatch.setenv("MVP_DB_URL_TEST", unsafe_url)
    gen_unsafe: Generator[Engine, None, None] = raw_db_engine()
    try:
        with pytest.raises(RuntimeError) as exc_unsafe:
            next(gen_unsafe)
        assert test_secret not in str(exc_unsafe.value)
    finally:
        gen_unsafe.close()

    # Teardown фикстуры tests/conftest.py::db_engine освобождает пул.
    monkeypatch.setenv("MVP_DB_URL_TEST", test_url)
    assert inspect.isgeneratorfunction(raw_db_engine)
    gen_ok: Generator[Engine, None, None] = raw_db_engine()
    created = next(gen_ok)
    orig_pool = created.pool
    disposed = False

    def _on_disposed(_engine: Engine) -> None:
        nonlocal disposed
        disposed = True

    event.listen(created, "engine_disposed", _on_disposed)
    try:
        gen_ok.close()
        assert disposed is True and created.pool is not orig_pool
    finally:
        event.remove(created, "engine_disposed", _on_disposed)
        if not disposed:
            created.dispose()
