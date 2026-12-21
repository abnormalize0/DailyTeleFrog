"""
Защита рабочей базы данных от разрушительного DDL (`drop_all`/`create_all`)
в unit- и e2e-фикстурах pytest (`src/conftest.py`, `tests/conftest.py`).

Модуль лежит в `src/tests/`, поэтому попадает в тестовый образ `code_server:test`,
проверяется полным Quality Gate (`black`, `ruff`, `mypy --strict`, `vulture`) и
автоматически исключается из продакшн-образа `code_server:1.0`.
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import NoReturn

from dotenv import dotenv_values
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from src.db import scheme

DEFAULT_MYSQL_PORT = 3306
TEST_DB_ENV_VAR = "MVP_DB_URL_TEST"
PROD_DB_ENV_VAR = "MVP_DB_URL_PRODUCTION"

# Имя тестовой схемы обязано содержать отдельный маркер `test` (целиком или
# отделённый `_`/`-`), чтобы случайные слова вроде `contest`/`latest` и рабочая
# схема `dailytelefrog` гарантированно отклонялись даже без `MVP_DB_URL_PRODUCTION`.
_TEST_SCHEMA_RE = re.compile(r"^(?:[a-z0-9_-]+[_-])?test(?:[_-][a-z0-9_-]+)?$")
_LOCALHOST_ALIASES = frozenset({"localhost", "localhost.localdomain"})


def is_test_schema_name(schema: str) -> bool:
    """Проверяет, что имя схемы MySQL явно помечено как тестовое.

    Допускает `test`, `test_*`, `*_test`, `test-*`, `*-test` (и сегмент
    `_test_` / `-test-`) без пробелов и спецсимволов, без учёта регистра.

    Args:
        schema: имя базы данных (схемы MySQL).

    Returns:
        `True`, если имя соответствует правилу тестовой схемы.
    """
    return bool(_TEST_SCHEMA_RE.fullmatch(schema.lower()))


def _fail_guard(message: str) -> NoReturn:
    """Поднимает `RuntimeError` из фрейма без URL и `env`, чтобы pytest
    не печатал аргументы с паролями при форматировании traceback.

    Args:
        message: уже очищенное от учётных данных сообщение об ошибке.

    Raises:
        RuntimeError: всегда.
    """
    raise RuntimeError(message) from None


def _parse_url_safe(raw_url: str, env_name: str) -> URL:
    """Разбирает SQLAlchemy URL без раскрытия исходной строки и пароля в ошибке.

    Args:
        raw_url: значение переменной окружения.
        env_name: имя переменной для диагностического сообщения.

    Returns:
        Разобранный объект `sqlalchemy.engine.URL`.

    Raises:
        RuntimeError: если строка не является корректным SQLAlchemy URL.
    """
    __tracebackhide__ = True
    try:
        return make_url(raw_url)
    except (ArgumentError, ValueError):
        # `from None` внутри `_fail_guard` отсекает исходный текст исключения
        # SQLAlchemy, который может содержать фрагмент невалидного URL с паролем.
        _fail_guard(f"{env_name} is not a valid SQLAlchemy URL (credentials omitted)")


def _canonical_host(host: str | None) -> str:
    """Нормализует имя хоста для сравнения серверов БД.

    Сводит пустой хост, `localhost`, `localhost.localdomain`, loopback-адреса
    (`127.0.0.0/8`, `::1`) и `0.0.0.0`/`::` к единому значению `localhost`,
    чтобы локальные алиасы одного экземпляра MySQL распознавались одинаково.

    Args:
        host: имя хоста из URL или `None`.

    Returns:
        Каноническое имя хоста в нижнем регистре.
    """
    if host is None or not host.strip():
        return "localhost"
    cleaned = host.strip().lower().rstrip(".")
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned in _LOCALHOST_ALIASES:
        return "localhost"
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return cleaned
    if ip.is_loopback or ip.is_unspecified:
        return "localhost"
    return ip.compressed


def _extract_unix_socket(url: URL) -> str | None:
    """Извлекает путь `unix_socket` из query-параметров URL, если он задан."""
    raw_socket = url.query.get("unix_socket")
    if isinstance(raw_socket, tuple):
        raw_socket = raw_socket[-1] if raw_socket else None
    if isinstance(raw_socket, str) and raw_socket.strip():
        return raw_socket.strip()
    return None


def _target_identity(
    url: URL, schema_override: str | None = None
) -> tuple[str, int, str]:
    """Возвращает нормализованный кортеж `(host, port, schema)` без учётных данных.

    Args:
        url: разобранный URL подключения к БД.
        schema_override: фактическое имя схемы (например, из `SELECT DATABASE()`),
            если нужно подставить его вместо `url.database`.

    Returns:
        Кортеж `(canonical_host, port_or_3306, schema_lower)`.
    """
    schema = schema_override if schema_override is not None else (url.database or "")
    port = url.port if url.port is not None else DEFAULT_MYSQL_PORT
    return (_canonical_host(url.host), port, schema.lower())


def _targets_match(
    test_url: URL,
    prod_url: URL,
    *,
    test_schema_override: str | None = None,
) -> bool:
    """Проверяет, указывают ли два URL на один и тот же сервер и схему MySQL.

    Игнорирует имя пользователя, пароль, драйвер (`mysql` vs `mysql+mysqldb`) и
    посторонние query-параметры; учитывает совпадение по `unix_socket` при
    одинаковой схеме, поскольку MySQL игнорирует порт при подключении через сокет.

    Args:
        test_url: URL тестовой БД.
        prod_url: URL рабочей БД.
        test_schema_override: фактическая схема тестового подключения, если известна.

    Returns:
        `True`, если цели совпадают.
    """
    test_id = _target_identity(test_url, schema_override=test_schema_override)
    prod_id = _target_identity(prod_url)
    if test_id == prod_id:
        return True

    test_socket = _extract_unix_socket(test_url)
    prod_socket = _extract_unix_socket(prod_url)
    return (
        test_socket is not None
        and prod_socket is not None
        and test_socket == prod_socket
        and test_id[2] == prod_id[2]
    )


def _format_target(url: URL, schema_override: str | None = None) -> str:
    """Форматирует цель подключения в виде `host:port/schema` без учётных данных."""
    host = _canonical_host(url.host)
    port = url.port if url.port is not None else DEFAULT_MYSQL_PORT
    schema = (
        schema_override if schema_override is not None else (url.database or "<none>")
    )
    return f"{host}:{port}/{schema}"


def _parse_prod_url_if_set(env: Mapping[str, str]) -> URL | None:
    """Разбирает `MVP_DB_URL_PRODUCTION`, если переменная задана и непуста.

    Fail-closed: непустая, но невалидная строка или URL без имени схемы
    блокирует тестовый DDL, чтобы опечатка в конфиге не обошла сверку.

    Args:
        env: словарь переменных окружения.

    Returns:
        Разобранный `URL` или `None`, если переменная не задана/пуста.

    Raises:
        RuntimeError: если `MVP_DB_URL_PRODUCTION` некорректен или без схемы.
    """
    __tracebackhide__ = True
    raw_prod = env.get(PROD_DB_ENV_VAR)
    if raw_prod is None or not raw_prod.strip():
        return None
    prod_url = _parse_url_safe(raw_prod.strip(), PROD_DB_ENV_VAR)
    if not prod_url.database or not prod_url.database.strip():
        _fail_guard(
            f"{PROD_DB_ENV_VAR} must specify a database schema name "
            f"(got {_format_target(prod_url)})"
        )
    return prod_url


def validate_test_db_url(
    test_url: str | URL,
    env: Mapping[str, str] | None = None,
) -> URL:
    """Проверяет URL тестовой БД до подключения и любого разрушительного DDL.

    Проверяет два независимых инварианта:
    1. Цель использует MySQL и имеет явное тестовое имя схемы (`test`, `*_test`,
       `test_*` и т.п.) — работает и без `MVP_DB_URL_PRODUCTION` (см. тикет 0143).
    2. Если `MVP_DB_URL_PRODUCTION` задана, нормализованная пара `(сервер, схема)`
       не совпадает с рабочей БД независимо от учётных данных и алиасов хоста.

    Args:
        test_url: строка подключения или `sqlalchemy.engine.URL` тестовой БД.
        env: отображение переменных окружения (по умолчанию `os.environ`).

    Returns:
        Проверенный `sqlalchemy.engine.URL`.

    Raises:
        RuntimeError: при нарушении любого условия безопасности.
    """
    __tracebackhide__ = True
    environ = os.environ if env is None else env
    if isinstance(test_url, URL):
        parsed_test = test_url
    else:
        stripped = test_url.strip()
        if not stripped:
            _fail_guard(f"{TEST_DB_ENV_VAR} is not set")
        parsed_test = _parse_url_safe(stripped, TEST_DB_ENV_VAR)

    if parsed_test.get_backend_name() != "mysql":
        _fail_guard(
            f"{TEST_DB_ENV_VAR} must use a MySQL backend "
            f"(got {parsed_test.get_backend_name()!r})"
        )

    schema = parsed_test.database
    if not schema or not schema.strip():
        _fail_guard(
            f"{TEST_DB_ENV_VAR} must specify a test database schema name "
            f"(got {_format_target(parsed_test)})"
        )

    if not is_test_schema_name(schema):
        _fail_guard(
            f"Refusing destructive test DDL against non-test schema "
            f"{_format_target(parsed_test)}: database name must clearly mark "
            f"a test schema (e.g. 'test' or '*_test')"
        )

    prod_url = _parse_prod_url_if_set(environ)
    if prod_url is not None and _targets_match(parsed_test, prod_url):
        _fail_guard(
            f"Refusing destructive test DDL: {TEST_DB_ENV_VAR} "
            f"({_format_target(parsed_test)}) targets the same MySQL server "
            f"and schema as {PROD_DB_ENV_VAR} ({_format_target(prod_url)})"
        )

    return parsed_test


def assert_safe_test_engine(
    engine: Engine,
    env: Mapping[str, str] | None = None,
) -> None:
    """Проверяет живой `Engine` до разрушительного DDL, включая `SELECT DATABASE()`.

    Помимо проверки URL, запрашивает активную схему напрямую у MySQL, чтобы
    исключить расхождение URL и фактической схемы сессии.

    Args:
        engine: SQLAlchemy Engine, который планируется использовать для DDL.
        env: отображение переменных окружения (по умолчанию `os.environ`).

    Raises:
        RuntimeError: если цель не является безопасной тестовой схемой.
    """
    __tracebackhide__ = True
    environ = os.environ if env is None else env
    parsed_test = validate_test_db_url(engine.url, env=environ)
    expected_schema = parsed_test.database or ""

    with engine.connect() as conn:
        active_schema = conn.scalar(text("SELECT DATABASE()"))

    if not isinstance(active_schema, str) or not active_schema:
        _fail_guard(
            f"Refusing destructive test DDL: active MySQL schema is empty "
            f"for {_format_target(parsed_test)}"
        )

    if not is_test_schema_name(active_schema):
        _fail_guard(
            f"Refusing destructive test DDL against active non-test schema "
            f"{_format_target(parsed_test, schema_override=active_schema)}"
        )

    if active_schema.lower() != expected_schema.lower():
        _fail_guard(
            f"Refusing destructive test DDL: active MySQL schema "
            f"{active_schema!r} does not match configured schema "
            f"{expected_schema!r}"
        )

    prod_url = _parse_prod_url_if_set(environ)
    if prod_url is not None and _targets_match(
        parsed_test, prod_url, test_schema_override=active_schema
    ):
        _fail_guard(
            f"Refusing destructive test DDL: active MySQL target "
            f"({_format_target(parsed_test, schema_override=active_schema)}) "
            f"matches {PROD_DB_ENV_VAR} ({_format_target(prod_url)})"
        )


def create_guarded_test_engine(
    dotenv_path: Path,
    env: Mapping[str, str] | None = None,
) -> Engine:
    """Читает `.env` (если `env` не передан), валидирует цель и создаёт Engine.

    Args:
        dotenv_path: путь к файлу `.env` (читается через `dotenv_values` без
            мутации `os.environ`; приоритет у уже заданных переменных из Docker
            или shell).
        env: явный словарь окружения для изолированных проверок (или `None` для
            чтения `.env` поверх `os.environ`).

    Returns:
        Проверенный SQLAlchemy `Engine`, подключённый к тестовой схеме MySQL.

    Raises:
        RuntimeError: если `MVP_DB_URL_TEST` не задана или не проходит защиту.
    """
    __tracebackhide__ = True
    if env is None:
        # Читаем .env в локальный словарь без мутации os.environ, чтобы
        # MVP_DB_URL_PRODUCTION из .env не утекала в окружение тестового процесса
        # (включая контейнер server-test без MVP_DB_URL_PRODUCTION).
        file_env = {
            key: val
            for key, val in dotenv_values(dotenv_path=dotenv_path).items()
            if val is not None
        }
        environ: Mapping[str, str] = {**file_env, **os.environ}
    else:
        environ = env

    raw_test_url = environ.get(TEST_DB_ENV_VAR, "")
    if not raw_test_url.strip():
        _fail_guard(f"{TEST_DB_ENV_VAR} is not set")

    cleaned_test_url = raw_test_url.strip()
    validate_test_db_url(cleaned_test_url, env=environ)
    engine = create_engine(cleaned_test_url)
    try:
        assert_safe_test_engine(engine, env=environ)
    except BaseException:
        engine.dispose()
        raise

    # Для локального запуска pytest вне Docker без предварительного `export`
    # прокидываем только проверенный MVP_DB_URL_TEST, если его ещё нет в os.environ.
    if env is None and not os.environ.get(TEST_DB_ENV_VAR):
        os.environ[TEST_DB_ENV_VAR] = cleaned_test_url

    return engine


def reset_test_schema(
    engine: Engine,
    env: Mapping[str, str] | None = None,
) -> None:
    """Пересоздаёт таблицы схемы `Base.metadata` только после проверки цели.

    Args:
        engine: SQLAlchemy Engine тестовой БД.
        env: отображение переменных окружения (по умолчанию `os.environ`).

    Returns:
        None
    """
    __tracebackhide__ = True
    assert_safe_test_engine(engine, env=env)
    scheme.Base.metadata.drop_all(engine)
    scheme.Base.metadata.create_all(engine)
