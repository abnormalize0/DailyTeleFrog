"""
Этот файл служит WSGI-точкой входа для Gunicorn: собирает Flask-приложение,
настраивает потоковый логгер, CORS и пул соединений SQLAlchemy без зависимости
от CLI `start.py` (см. decisions/0023-gunicorn-wsgi-server.md).
"""

import os

from flask import Flask

from .. import log
from . import api, shared

# Явный реэкспорт `api` сохраняет side-effect импорт регистрации маршрутов и
# `OPTIONS` видимым для статических проверок без директив подавления.
__all__ = ["api", "create_app"]

_SERVER_MODE_ENV_VARS: dict[str, str] = {
    "production": "MVP_DB_URL_PRODUCTION",
    "test": "MVP_DB_URL_TEST",
}


def create_app(server_mode: str = "production") -> Flask:
    """Создаёт и настраивает Flask-приложение для WSGI-сервера.

    Вызывается в каждом воркере Gunicorn после `fork` (без `--preload`),
    чтобы каждый процесс получил собственный пул соединений SQLAlchemy.

    Args:
        server_mode: режим запуска ("production" или "test").

    Returns:
        Настроенный экземпляр Flask-приложения.
    """
    env_name = _SERVER_MODE_ENV_VARS.get(server_mode)
    if env_name is None:
        raise ValueError(f"Unsupported server_mode: {server_mode!r}")

    url = os.getenv(env_name)
    if not url:
        raise RuntimeError(f"{env_name} is not set")

    log.setup_api_logger()
    shared.configure_cors(os.getenv("CORS_ORIGINS"))
    shared.init_db(url)
    return shared.app
