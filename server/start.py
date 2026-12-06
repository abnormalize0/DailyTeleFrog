"""
Этот файл служит для хранения логики запуска сервера и настройки потокового
логгера API (`stdout`).
"""

import argparse
import logging
import os
import sys

from src import config
from src.api import api


def standard_configuration(log_name: str) -> None:
    """Настраивает потоковый логгер (`stdout`) с форматом времени, уровня и сообщения.

    Вывод в поток вместо файла исключает гонки записи между воркерами WSGI и
    передаёт ротацию логов контейнеру/оркестратору.

    Args:
        log_name: имя логгера.

    Returns:
        None
    """
    logger = logging.getLogger(log_name)
    logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)


def set_up_loggers() -> None:
    """Настраивает потоковый логгер API.

    Args:
        None

    Returns:
        None
    """
    standard_configuration(config.log_server_api.path)


def main() -> None:
    """Разбирает аргументы CLI, настраивает логгер и запускает сервер.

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

    set_up_loggers()
    if flags["test"]:
        api.run_server(server_mode="test")
    else:
        api.run_server()


if __name__ == "__main__":
    main()
