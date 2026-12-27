"""
Сборщики диагностик для Quality Gate: ruff, mypy, vulture,
поиск директив подавления и проверка парных тестов маршрутов.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import tokenize

SERVER_ROOT = Path(__file__).resolve().parent.parent

SUPPRESSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("noqa", re.compile(r"#\s*(?:(?:ruff|flake8):\s*)?noqa\b", re.IGNORECASE)),
    ("type-ignore", re.compile(r"#\s*type:\s*ignore\b", re.IGNORECASE)),
    ("pylint-disable", re.compile(r"#\s*pylint:\s*disable\b", re.IGNORECASE)),
    ("pyright-ignore", re.compile(r"#\s*pyright:\s*ignore\b", re.IGNORECASE)),
    ("mypy-ignore", re.compile(r"#\s*mypy:", re.IGNORECASE)),
    ("fmt-off", re.compile(r"#\s*fmt:\s*(?:off|skip)\b", re.IGNORECASE)),
)

MYPY_LINE_RE = re.compile(r"^(.+?):(\d+):\s*(error|warning):\s*(.+?)\s+\[([^\]]+)\]$")
VULTURE_LINE_RE = re.compile(r"^(.+?):(\d+):\s*(.+)$")


@dataclass(frozen=True)
class Finding:
    """Единичное нарушение, выявленное проверкой качества.

    Args:
        file: относительный путь к файлу от корня `server/`.
        code: идентификатор правила или категории.
        detail: человекочитаемое описание нарушения со строкой.
    """

    file: str
    code: str
    detail: str


def normalize_path(raw_path: str) -> str:
    """Нормализует путь относительно `SERVER_ROOT` в POSIX-формате.

    Args:
        raw_path: исходный путь (абсолютный или относительный).

    Returns:
        Относительный POSIX-путь от `server/`.
    """
    candidate = Path(raw_path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(SERVER_ROOT).as_posix()
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix().removeprefix("./")


def run_tool(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Запускает инструмент в каталоге `SERVER_ROOT` с `PYTHONPATH`.

    Args:
        args: команда и аргументы для запуска.

    Returns:
        Результат выполнения `subprocess.run`.
    """
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    root_str = str(SERVER_ROOT)
    # Явно добавляем корень server/ в PYTHONPATH, чтобы инструменты находили src.
    env["PYTHONPATH"] = f"{root_str}:{existing_pp}" if existing_pp else root_str
    return subprocess.run(
        args,
        cwd=SERVER_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _deployment_targets() -> list[str]:
    """Возвращает Python-скрипты из `deployment/` для проверок Quality Gate."""
    scoped_env_path = SERVER_ROOT / "deployment" / "scoped_env.py"
    if scoped_env_path.is_file():
        return ["deployment/scoped_env.py"]
    return []


def collect_ruff_findings(python_bin: str) -> list[Finding]:
    """Запускает ruff и собирает все предупреждения и ошибки.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Список нарушений `Finding`.
    """
    proc = run_tool(
        [
            python_bin,
            "-m",
            "ruff",
            "check",
            "--output-format=json",
            "src",
            "tests",
            "start.py",
            "quality",
            *_deployment_targets(),
        ]
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"ruff failed ({proc.returncode}): {proc.stderr.strip()}")
    if not proc.stdout.strip():
        return []
    raw_loaded: object = json.loads(proc.stdout)
    if not isinstance(raw_loaded, list):
        raise RuntimeError("ruff returned unexpected JSON structure")
    findings: list[Finding] = []
    for item in raw_loaded:
        if not isinstance(item, dict):
            continue
        rel_file = normalize_path(str(item["filename"]))
        code = str(item.get("code") or "RUFF")
        location = item.get("location")
        row = int(location["row"]) if isinstance(location, dict) else 0
        msg = str(item["message"])
        findings.append(Finding(rel_file, code, f"{rel_file}:{row} [{code}] {msg}"))
    return findings


def collect_mypy_findings(python_bin: str) -> list[Finding]:
    """Запускает mypy в строгом режиме для `src`/`start.py`/`tests` и `quality/`.

    `quality/` проверяется отдельным вызовом, потому что `mypy_path = "quality"` в
    `pyproject.toml` делает её корнем поиска модулей и совместный прогон с `src/`
    может приводить к конфликтам имён.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Список нарушений `Finding`.
    """
    findings: list[Finding] = []
    for targets in (
        ["src", "start.py", "tests", *_deployment_targets()],
        ["quality"],
    ):
        proc = run_tool([python_bin, "-m", "mypy", *targets])
        target_findings: list[Finding] = []
        unparsed_errors: list[str] = []
        for raw_line in proc.stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            match = MYPY_LINE_RE.match(line)
            if match:
                raw_file, line_no, _sev, msg, code = match.groups()
                rel_file = normalize_path(raw_file)
                target_findings.append(
                    Finding(rel_file, code, f"{rel_file}:{line_no} [{code}] {msg}")
                )
            elif ": error:" in line or line.startswith("error:"):
                unparsed_errors.append(line)

        # Код 2 или нераспарсенная ошибка — фатальный сбой mypy (синтаксис/конфиг).
        if proc.returncode not in (0, 1) or unparsed_errors:
            detail = "\n".join(unparsed_errors) or (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"mypy failed ({proc.returncode}): {detail}")
        if proc.returncode != 0 and not target_findings:
            err = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"mypy failed without diagnostics: {err}")
        findings.extend(target_findings)
    return findings


def collect_vulture_findings(python_bin: str) -> list[Finding]:
    """Запускает vulture для поиска потенциально мёртвого prod-кода.

    Передаёт в `vulture` явный список из `iter_source_files(include_tests=False)`,
    чтобы вызовы из `src/**/tests/`, `quality/tests/` и `conftest.py` не «оживляли»
    неиспользуемые функции. Фильтрация ведётся относительно `SERVER_ROOT`, поэтому
    проверка не зависит от имён родительских каталогов выше корня проекта.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Список находок `Finding`.
    """
    # `quality/vulture_whitelist.py` уже входит в `iter_source_files` ровно один раз,
    # поэтому передавать его отдельным аргументом не нужно.
    targets = [
        normalize_path(str(path)) for path in iter_source_files(include_tests=False)
    ]
    if not targets:
        return []
    proc = run_tool([python_bin, "-m", "vulture", *targets])
    # У vulture: 0 — чисто, 3 — найден мёртвый код, 1 — синтаксическая/входная ошибка.
    if proc.returncode not in (0, 3):
        err = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"vulture failed ({proc.returncode}): {err}")
    findings: list[Finding] = []
    for line in proc.stdout.splitlines():
        match = VULTURE_LINE_RE.match(line.strip())
        if not match:
            continue
        raw_file, line_no, msg = match.groups()
        rel_file = normalize_path(raw_file)
        findings.append(Finding(rel_file, msg, f"{rel_file}:{line_no} {msg}"))
    return findings


def iter_source_files(include_tests: bool = True) -> list[Path]:
    """Возвращает список Python-файлов проекта (без `.venv` и кэшей).

    Args:
        include_tests: включать ли тесты и conftest (`tests/`, `src/**/tests/`,
            `quality/tests/`).

    Returns:
        Отсортированный список путей к `.py` файлам.
    """
    files: list[Path] = []
    start_path = SERVER_ROOT / "start.py"
    if start_path.is_file():
        files.append(start_path)
    scoped_env_path = SERVER_ROOT / "deployment" / "scoped_env.py"
    if scoped_env_path.is_file():
        files.append(scoped_env_path)
    roots = [SERVER_ROOT / "src", SERVER_ROOT / "quality"]
    if include_tests:
        roots.append(SERVER_ROOT / "tests")
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            rel_parts = path.relative_to(SERVER_ROOT).parts
            if "__pycache__" in rel_parts:
                continue
            if not include_tests and (
                "tests" in rel_parts or path.name == "conftest.py"
            ):
                continue
            files.append(path)
    return sorted(files)


def collect_suppression_findings() -> list[Finding]:
    """Ищет директивы подавления линтера/тайпчекера в комментариях кода.

    Args:
        Нет.

    Returns:
        Список найденных директив подавления `Finding`.
    """
    findings: list[Finding] = []
    for path in iter_source_files(include_tests=True):
        rel_file = normalize_path(str(path))
        with path.open("rb") as fh:
            for tok in tokenize.tokenize(fh.readline):
                if tok.type != tokenize.COMMENT:
                    continue
                for code, pattern in SUPPRESSION_PATTERNS:
                    if pattern.search(tok.string):
                        msg = tok.string.strip()
                        findings.append(
                            Finding(
                                rel_file,
                                code,
                                f"{rel_file}:{tok.start[0]} [{code}] {msg}",
                            )
                        )
    return findings


def _collect_file_test_names(test_file: Path) -> set[str]:
    """Собирает имена top-level `test_*` функций из одного файла."""
    if not test_file.is_file():
        return set()
    tree = ast.parse(test_file.read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }


def collect_missing_route_tests() -> list[str]:
    """Проверяет, что каждый `api_<метод>_<тип>` имеет парный `test_<метод>_<тип>`.

    Args:
        Нет.

    Returns:
        Список описаний маршрутов без парного e2e-теста.
    """
    routes_dir = SERVER_ROOT / "src" / "api" / "routes"
    e2e_dir = SERVER_ROOT / "tests" / "spec" / "routes"
    if not routes_dir.is_dir():
        return []

    missing: list[str] = []
    for route_file in sorted(routes_dir.glob("*.py")):
        if route_file.name == "__init__.py":
            continue
        paired_test_file = e2e_dir / f"test_{route_file.name}"
        test_funcs = _collect_file_test_names(paired_test_file)
        tree = ast.parse(route_file.read_text(encoding="utf-8"))
        rel_route = normalize_path(str(route_file))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("api_"):
                expected = "test_" + node.name[len("api_") :]
                if expected not in test_funcs:
                    missing.append(
                        f"{rel_route}: {node.name} -> нет {expected} "
                        f"в tests/spec/routes/test_{route_file.name}"
                    )
    return missing
