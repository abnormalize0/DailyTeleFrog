"""
Идемпотентная инициализация схемы БД с нуля (без зависимости от pytest).

Используется в `make init-db` и `make run` для создания таблиц в чистой MySQL
из моделей `src.db.scheme` до старта воркеров Gunicorn, чтобы воркеры не
конкурировали за DDL при параллельном `fork`.
"""

from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import Engine, create_engine

from . import scheme

_MODE_ENV_VARS: dict[str, str] = {
    "production": "MVP_DB_URL_PRODUCTION",
    "test": "MVP_DB_URL_TEST",
}


def resolve_db_url(mode: str = "production") -> str:
    """Возвращает URL подключения к БД для выбранного режима запуска.

    Args:
        mode: режим окружения (`"production"` или `"test"`).

    Returns:
        Строка подключения SQLAlchemy из соответствующей переменной окружения.

    Raises:
        ValueError: если передан неизвестный режим.
        RuntimeError: если целевая переменная окружения не задана или пуста.
    """
    env_name = _MODE_ENV_VARS.get(mode)
    if env_name is None:
        raise ValueError(f"Unsupported init_db mode: {mode!r}")

    url = os.getenv(env_name)
    if not url:
        raise RuntimeError(f"{env_name} is not set")
    return url


def init_db_schema(engine: Engine) -> None:
    """Идемпотентно создаёт отсутствующие таблицы схемы в переданной БД.

    Args:
        engine: инициализированный SQLAlchemy Engine.

    Returns:
        None
    """
    # `checkfirst=True` по умолчанию в SQLAlchemy: уже существующие таблицы
    # не пересоздаются и данные в них сохраняются.
    scheme.Base.metadata.create_all(engine)


def init_db_from_env(mode: str = "production") -> None:
    """Создаёт схему БД по переменной окружения для выбранного режима.

    Args:
        mode: режим окружения (`"production"` или `"test"`).

    Returns:
        None
    """
    url = resolve_db_url(mode)
    engine = create_engine(url)
    try:
        init_db_schema(engine)
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> None:
    """Точка входа CLI `python3 -m src.db.init_db`.

    Args:
        argv: список аргументов командной строки (по умолчанию `sys.argv[1:]`).

    Returns:
        None
    """
    parser = argparse.ArgumentParser(
        description="Идемпотентно создаёт таблицы DailyTeleFrog в MySQL."
    )
    parser.add_argument(
        "--mode",
        choices=tuple(_MODE_ENV_VARS),
        default="production",
        help=(
            "Режим окружения, определяющий переменную URL БД "
            "(по умолчанию production)."
        ),
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    init_db_from_env(args.mode)


if __name__ == "__main__":
    main()
