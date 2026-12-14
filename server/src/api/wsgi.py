"""
Этот файл служит WSGI-точкой входа для Gunicorn: собирает Flask-приложение,
настраивает потоковый логгер, CORS и пул соединений SQLAlchemy без зависимости
от CLI `start.py` (см. decisions/0023-gunicorn-wsgi-server.md).
"""

import os

from flask import Flask

from .. import config, log
from . import api, shared

# Явный реэкспорт `api` сохраняет side-effect импорт регистрации маршрутов
# видимым для статических проверок без директив подавления.
__all__ = ["api", "create_app"]


def create_app(server_mode: str = "production") -> Flask:
    """Создаёт и настраивает Flask-приложение для WSGI-сервера.

    Вызывается в каждом воркере Gunicorn после `fork` (без `--preload`),
    чтобы каждый процесс получил собственный пул соединений SQLAlchemy.

    Args:
        server_mode: режим запуска ("production" или "test").

    Returns:
        Настроенный экземпляр Flask-приложения.
    """
    url = config.resolve_db_url(server_mode, mode_label="server_mode")

    log.setup_api_logger()
    shared.configure_cors(os.getenv("CORS_ORIGINS"))
    shared.init_db(url)
    return shared.app
