"""
Unit-тесты для `deployment/scoped_env.py`: парсинг `.env`, строгий отбор
переменных по ролям контейнеров, очистка чужих управляемых секретов из
окружения процесса `docker` и CLI-сценарии (включая негативные).
"""

from __future__ import annotations

import json
from pathlib import Path
import stat
import sys

import pytest

from deployment import scoped_env

_FULL_ENV: dict[str, str] = {
    "MYSQL_ROOT_PASSWORD": "root_secret_value",
    "MYSQL_DATABASE": "dailytelefrog",
    "MYSQL_TEST_DATABASE": "dailytelefrog_test",
    "MYSQL_USER": "dtf_user",
    "MYSQL_PASSWORD": "db_secret_value",
    "MVP_PATH": "/app",
    "MVP_DB_URL_PRODUCTION": "mysql://dtf_user:prod_pw@db:3306/dailytelefrog",
    "MVP_DB_URL_TEST": "mysql://dtf_user:test_pw@db-test:3306/dailytelefrog_test",
    "CORS_ORIGINS": "https://example.com",
}


def test_parse_env_file_supports_comments_exports_quotes_and_equals(
    tmp_path: Path,
) -> None:
    """`parse_env_file` читает комментарии, `export`, кавычки и `=` в значениях."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# комментарий",
                "   ",
                "PLAIN=abc",
                "export EXPORTED = 'single quoted'",
                'DOUBLE="double quoted"',
                "URL=mysql://u:p@host:3306/db?charset=utf8mb4&foo=bar",
                "EMPTY=",
            ]
        ),
        encoding="utf-8",
    )

    parsed = scoped_env.parse_env_file(env_file)
    assert parsed == {
        "PLAIN": "abc",
        "EXPORTED": "single quoted",
        "DOUBLE": "double quoted",
        "URL": "mysql://u:p@host:3306/db?charset=utf8mb4&foo=bar",
        "EMPTY": "",
    }


def test_parse_env_file_rejects_missing_and_malformed_files(tmp_path: Path) -> None:
    """Отсутствующий файл, строка без `=` и пустое имя переменной дают RuntimeError."""
    with pytest.raises(RuntimeError, match="Env file not found"):
        scoped_env.parse_env_file(tmp_path / "missing.env")

    no_eq = tmp_path / "no_eq.env"
    no_eq.write_text("BROKEN_LINE\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Invalid syntax"):
        scoped_env.parse_env_file(no_eq)

    empty_key = tmp_path / "empty_key.env"
    empty_key.write_text(" =value\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Empty variable name"):
        scoped_env.parse_env_file(empty_key)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (
            "db",
            {
                "MYSQL_ROOT_PASSWORD": "root_secret_value",
                "MYSQL_DATABASE": "dailytelefrog",
                "MYSQL_USER": "dtf_user",
                "MYSQL_PASSWORD": "db_secret_value",
            },
        ),
        (
            "init-db",
            {
                "MVP_DB_URL_PRODUCTION": (
                    "mysql://dtf_user:prod_pw@db:3306/dailytelefrog"
                ),
            },
        ),
        (
            "server",
            {
                "MVP_DB_URL_PRODUCTION": (
                    "mysql://dtf_user:prod_pw@db:3306/dailytelefrog"
                ),
                "CORS_ORIGINS": "https://example.com",
            },
        ),
        (
            "db-test",
            {
                "MYSQL_USER": "dtf_user",
                "MYSQL_PASSWORD": "db_secret_value",
                "MYSQL_DATABASE": "dailytelefrog_test",
                "MYSQL_RANDOM_ROOT_PASSWORD": "1",
            },
        ),
        (
            "server-test",
            {
                "MVP_DB_URL_TEST": (
                    "mysql://dtf_user:test_pw@db-test:3306/dailytelefrog_test"
                ),
                "MVP_PATH": "/app",
            },
        ),
    ],
)
def test_build_scoped_env_isolates_variables_per_role(
    role: str,
    expected: dict[str, str],
) -> None:
    """Каждая роль получает строго свой белый список без утечки чужих секретов."""
    assert scoped_env.build_scoped_env(role, _FULL_ENV) == expected


def test_build_scoped_env_optional_and_mapped_fallback() -> None:
    """Пустые optional опускаются; `db-test` берёт `MYSQL_DATABASE` при пустом test."""
    server_env = scoped_env.build_scoped_env(
        "server",
        {"MVP_DB_URL_PRODUCTION": _FULL_ENV["MVP_DB_URL_PRODUCTION"]},
    )
    assert server_env == {"MVP_DB_URL_PRODUCTION": _FULL_ENV["MVP_DB_URL_PRODUCTION"]}

    db_test_env = scoped_env.build_scoped_env(
        "db-test",
        {
            "MYSQL_USER": "dtf_user",
            "MYSQL_PASSWORD": "db_secret_value",
            "MYSQL_DATABASE": "fallback_test_db",
            "MYSQL_TEST_DATABASE": "",
        },
    )
    assert db_test_env == {
        "MYSQL_USER": "dtf_user",
        "MYSQL_PASSWORD": "db_secret_value",
        "MYSQL_DATABASE": "fallback_test_db",
        "MYSQL_RANDOM_ROOT_PASSWORD": "1",
    }


def test_build_scoped_env_rejects_unknown_role_and_missing_required() -> None:
    """Неизвестная роль и пропуск обязательных переменных отклоняются явно."""
    with pytest.raises(RuntimeError, match="Unknown container role"):
        scoped_env.build_scoped_env("unknown-role", _FULL_ENV)

    with pytest.raises(RuntimeError, match="MVP_DB_URL_TEST"):
        scoped_env.build_scoped_env("server-test", {})

    with pytest.raises(RuntimeError, match="MYSQL_TEST_DATABASE or MYSQL_DATABASE"):
        scoped_env.build_scoped_env(
            "db-test",
            {"MYSQL_USER": "u", "MYSQL_PASSWORD": "p"},
        )


def test_build_docker_run_command_passes_only_names_without_values() -> None:
    """Команда `docker run` получает только `-e NAME` в детерминированном порядке."""
    scoped = {
        "Z_KEY": "top_secret_z",
        "A_KEY": "top_secret_a",
    }
    cmd = scoped_env.build_docker_run_command(
        scoped, ["-d", "--name=srv", "code_server:1.0"], docker_bin="/usr/bin/docker"
    )
    assert cmd == [
        "/usr/bin/docker",
        "run",
        "-e",
        "A_KEY",
        "-e",
        "Z_KEY",
        "-d",
        "--name=srv",
        "code_server:1.0",
    ]
    assert all("top_secret" not in arg for arg in cmd)


def test_build_child_environ_strips_foreign_managed_vars() -> None:
    """Управляемые переменные из shell хоста не утекают в дочерний процесс `docker`."""
    base_env = {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "MVP_DB_URL_PRODUCTION": "mysql://u:leaked_prod@db/prod",
        "MYSQL_ROOT_PASSWORD": "leaked_root_password",
    }
    scoped = {"MVP_DB_URL_TEST": "mysql://u:test@db-test/test_db"}
    child = scoped_env.build_child_environ(base_env, scoped)
    assert child == {
        "PATH": "/usr/bin",
        "HOME": "/home/tester",
        "MVP_DB_URL_TEST": "mysql://u:test@db-test/test_db",
    }
    assert "MVP_DB_URL_PRODUCTION" not in child
    assert "MYSQL_ROOT_PASSWORD" not in child


def test_main_cli_error_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI возвращает код 1 при отсутствии docker-аргументов, .env или docker в PATH."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MVP_DB_URL_TEST=mysql://u:p@db-test/test_db\n", encoding="utf-8"
    )

    assert (
        scoped_env.main(["--role", "server-test", "--env-file", str(env_file), "--"])
        == 1
    )
    assert "missing docker run arguments" in capsys.readouterr().err

    assert (
        scoped_env.main(
            [
                "--role",
                "server-test",
                "--env-file",
                str(tmp_path / "absent.env"),
                "--",
                "img",
            ]
        )
        == 1
    )
    assert "Env file not found" in capsys.readouterr().err

    monkeypatch.setenv("PATH", "")
    assert (
        scoped_env.main(
            ["--role", "server-test", "--env-file", str(env_file), "--", "img"]
        )
        == 1
    )
    assert "docker executable not found" in capsys.readouterr().err


def test_main_executes_docker_with_scoped_env_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сквозной CLI-запуск передаёт процессу `docker` только переменные роли."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(f"{k}={v}" for k, v in _FULL_ENV.items()) + "\n",
        encoding="utf-8",
    )
    report_path = tmp_path / "docker_invocation.json"
    fake_docker = tmp_path / "docker"
    fake_docker.write_text(
        "\n".join(
            [
                f"#!{sys.executable}",
                "import json, os, sys",
                "from pathlib import Path",
                f"Path({str(report_path)!r}).write_text(",
                "    json.dumps({'argv': sys.argv[1:], 'env': dict(os.environ)}),",
                "    encoding='utf-8',",
                ")",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IXUSR)

    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", "mysql://host:leaked@db/prod")
    monkeypatch.setenv("MYSQL_ROOT_PASSWORD", "host_leaked_root")

    rc = scoped_env.main(
        [
            "--role",
            "server-test",
            "--env-file",
            str(env_file),
            "--",
            "-d",
            "--name=server-test",
            "code_server:test",
        ]
    )
    assert rc == 0

    recorded = json.loads(report_path.read_text(encoding="utf-8"))
    assert recorded["argv"] == [
        "run",
        "-e",
        "MVP_DB_URL_TEST",
        "-e",
        "MVP_PATH",
        "-d",
        "--name=server-test",
        "code_server:test",
    ]
    child_env = recorded["env"]
    assert child_env["MVP_DB_URL_TEST"] == _FULL_ENV["MVP_DB_URL_TEST"]
    assert child_env["MVP_PATH"] == _FULL_ENV["MVP_PATH"]
    assert "MVP_DB_URL_PRODUCTION" not in child_env
    assert "MYSQL_ROOT_PASSWORD" not in child_env
    assert "CORS_ORIGINS" not in child_env
