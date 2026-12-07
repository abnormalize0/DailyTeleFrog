"""
Этот файл служит для локального запуска dev-сервера Flask (`127.0.0.1:5000`)
через общую WSGI-фабрику `src.api.wsgi.create_app`. В продакшне и e2e-тестах
сервер запускается через Gunicorn (см. decisions/0023-gunicorn-wsgi-server.md).
"""

import argparse
import os
import sys

from src import log
from src.api import wsgi

set_up_loggers = log.setup_api_logger


def main() -> None:
    """Разбирает аргументы CLI и запускает локальный dev-сервер Flask.

    Args:
        None

    Returns:
        None
    """
    # RawTextHelpFormatter support multistring comments
    parser = argparse.ArgumentParser(formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument(
        "-t", "--test", action="store_true", help="Run server in test mode"
    )
    parser.add_argument("--working-directory", help="Set work directory for server")

    flags = vars(parser.parse_args(sys.argv[1:]))

    path = flags["working_directory"]
    if path:
        if not os.path.exists(os.path.join(os.getcwd(), path)):
            os.mkdir(path)
        os.chdir(path)

    server_mode = "test" if flags["test"] else "production"
    app = wsgi.create_app(server_mode=server_mode)
    app.run(host="127.0.0.1", port=5000)


if __name__ == "__main__":
    main()
