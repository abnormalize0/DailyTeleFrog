"""
Запуск Docker-контейнеров с ограниченным набором переменных окружения по роли.

Вместо передачи общего `--env-file .env` каждому контейнеру скрипт читает файл
окружения, отбирает строго разрешённые для роли переменные и передаёт их в
`docker run` флагами `-e NAME` (значения передаются через окружение процесса
`docker`, не попадая в `argv`/`ps` и без создания временных файлов на диске).
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys


@dataclass(frozen=True)
class RoleSpec:
    """Набор переменных окружения, допустимых для конкретной роли контейнера."""

    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    static: tuple[tuple[str, str], ...] = ()
    # Пары `(целевое_имя, (источник_1, источник_2, ...))`: подставляется первое
    # непустое значение из списка источников (например, MYSQL_DATABASE для db-test).
    mapped_required: tuple[tuple[str, tuple[str, ...]], ...] = ()


ROLE_SPECS: dict[str, RoleSpec] = {
    # Рабочий контейнер MySQL (make run).
    "db": RoleSpec(
        required=(
            "MYSQL_ROOT_PASSWORD",
            "MYSQL_DATABASE",
            "MYSQL_USER",
            "MYSQL_PASSWORD",
        ),
    ),
    # Одноразовый контейнер идемпотентной инициализации схемы (make init-db).
    "init-db": RoleSpec(
        required=("MVP_DB_URL_PRODUCTION",),
    ),
    # Продакшн-контейнер приложения Gunicorn (make run / make restart-server).
    "server": RoleSpec(
        required=("MVP_DB_URL_PRODUCTION",),
        optional=("CORS_ORIGINS",),
    ),
    # Изолированный контейнер MySQL для тестов (make test-env).
    # Рабочий MYSQL_ROOT_PASSWORD в тестовое окружение не передаётся:
    # используется случайный root-пароль официального образа MySQL.
    "db-test": RoleSpec(
        required=("MYSQL_USER", "MYSQL_PASSWORD"),
        static=(("MYSQL_RANDOM_ROOT_PASSWORD", "1"),),
        mapped_required=(
            ("MYSQL_DATABASE", ("MYSQL_TEST_DATABASE", "MYSQL_DATABASE")),
        ),
    ),
    # Контейнер запуска unit- и e2e-тестов (make test-env / test / test-unit).
    # MVP_DB_URL_PRODUCTION, MYSQL_* и CORS_ORIGINS не передаются.
    "server-test": RoleSpec(
        required=("MVP_DB_URL_TEST",),
        optional=("MVP_PATH",),
    ),
}

# Все управляемые переменные проекта: очищаются из окружения процесса docker
# перед подстановкой scoped-набора, чтобы случайный export в shell хоста не
# смешивался с ролью контейнера.
ALL_MANAGED_ENV_VARS: frozenset[str] = frozenset(
    {
        "MYSQL_ROOT_PASSWORD",
        "MYSQL_DATABASE",
        "MYSQL_TEST_DATABASE",
        "MYSQL_USER",
        "MYSQL_PASSWORD",
        "MYSQL_RANDOM_ROOT_PASSWORD",
        "MVP_PATH",
        "MVP_DB_URL_PRODUCTION",
        "MVP_DB_URL_TEST",
        "CORS_ORIGINS",
    }
)


def parse_env_file(path: Path) -> dict[str, str]:
    """Читает `.env`-файл формата `KEY=VALUE` без исполнения shell-кода.

    Args:
        path: путь к файлу переменных окружения.

    Returns:
        Словарь `{имя_переменной: значение}`.

    Raises:
        RuntimeError: если файл не найден или содержит синтаксически битую строку.
    """
    if not path.is_file():
        raise RuntimeError(f"Env file not found: {path}")

    values: dict[str, str] = {}
    for lineno, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            raise RuntimeError(
                f"Invalid syntax at {path}:{lineno} (expected KEY=VALUE)"
            )

        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not key:
            raise RuntimeError(f"Empty variable name at {path}:{lineno}")

        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def build_scoped_env(role: str, env_values: Mapping[str, str]) -> dict[str, str]:
    """Отбирает словарь переменных окружения строго для указанной роли.

    Args:
        role: имя роли из `ROLE_SPECS`.
        env_values: словарь переменных, прочитанный из `ENV_FILE`.

    Returns:
        Словарь `{имя: значение}` только для этой роли.

    Raises:
        RuntimeError: при неизвестной роли или отсутствии обязательных переменных.
    """
    spec = ROLE_SPECS.get(role)
    if spec is None:
        supported = ", ".join(sorted(ROLE_SPECS))
        raise RuntimeError(f"Unknown container role {role!r}; expected: {supported}")

    scoped: dict[str, str] = {}
    missing: list[str] = []

    for key in spec.required:
        val = env_values.get(key, "")
        if not val:
            missing.append(key)
        else:
            scoped[key] = val

    for target_key, source_keys in spec.mapped_required:
        chosen = ""
        for src_key in source_keys:
            candidate = env_values.get(src_key, "")
            if candidate:
                chosen = candidate
                break
        if not chosen:
            missing.append(" or ".join(source_keys))
        else:
            scoped[target_key] = chosen

    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(f"Missing required variable(s) for role {role!r}: {joined}")

    for key in spec.optional:
        val = env_values.get(key, "")
        if val:
            scoped[key] = val

    for key, val in spec.static:
        scoped[key] = val

    return scoped


def build_docker_run_command(
    scoped_env: Mapping[str, str],
    docker_args: list[str],
    docker_bin: str = "docker",
) -> list[str]:
    """Собирает команду `docker run` с флагами `-e NAME` без значений в argv.

    Args:
        scoped_env: отобранные переменные окружения роли.
        docker_args: аргументы `docker run` (опции, образ и команда контейнера).
        docker_bin: путь к исполняемому файлу `docker`.

    Returns:
        Полный список аргументов для запуска `docker run`.
    """
    env_flags: list[str] = []
    for key in sorted(scoped_env):
        env_flags.extend(["-e", key])
    return [docker_bin, "run", *env_flags, *docker_args]


def build_child_environ(
    base_env: Mapping[str, str], scoped_env: Mapping[str, str]
) -> dict[str, str]:
    """Готовит окружение дочернего процесса `docker` без лишних секретов проекта.

    Args:
        base_env: текущее окружение хоста (`os.environ`).
        scoped_env: отобранные переменные окружения роли.

    Returns:
        Окружение для запуска `docker`.
    """
    child_env = {
        key: val for key, val in base_env.items() if key not in ALL_MANAGED_ENV_VARS
    }
    child_env.update(scoped_env)
    return child_env


def main(argv: list[str] | None = None) -> int:
    """Точка входа CLI: парсит аргументы, фильтрует env и запускает `docker run`."""
    parser = argparse.ArgumentParser(
        description="Запускает docker run с ограниченным набором переменных для роли."
    )
    parser.add_argument(
        "--role",
        required=True,
        choices=tuple(ROLE_SPECS),
        help="Роль контейнера (определяет белый список переменных).",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Путь к файлу окружения (по умолчанию .env).",
    )
    parser.add_argument(
        "docker_args",
        nargs=argparse.REMAINDER,
        help="Аргументы для `docker run` после `--`.",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    docker_args: list[str] = list(args.docker_args)
    if docker_args and docker_args[0] == "--":
        docker_args = docker_args[1:]
    if not docker_args:
        print(
            "scoped_env error: missing docker run arguments after `--`",
            file=sys.stderr,
        )
        return 1

    try:
        env_values = parse_env_file(Path(args.env_file))
        scoped_env = build_scoped_env(args.role, env_values)
    except RuntimeError as exc:
        print(f"scoped_env error: {exc}", file=sys.stderr)
        return 1

    docker_bin = shutil.which("docker")
    if docker_bin is None:
        print("scoped_env error: docker executable not found in PATH", file=sys.stderr)
        return 1

    cmd = build_docker_run_command(scoped_env, docker_args, docker_bin=docker_bin)
    child_env = build_child_environ(os.environ, scoped_env)
    return subprocess.run(cmd, env=child_env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
