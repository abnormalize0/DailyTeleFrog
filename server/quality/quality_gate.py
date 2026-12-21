"""
Детерминированный Quality Gate для server/: запускает проверки стиля, типизации,
архитектурных границ, мёртвого кода, циклов и парных тестов маршрутов (zero-tolerance).
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tokenize

from cycle_check import find_import_cycles
from quality_checks import (
    collect_missing_route_tests,
    collect_mypy_findings,
    collect_ruff_findings,
    collect_suppression_findings,
    collect_vulture_findings,
    run_tool,
)


def check_strict_tools(python_bin: str) -> list[str]:
    """Запускает black, import-linter, проверку циклов и тестов маршрутов.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Список ошибок (пустой при успехе).
    """
    errors: list[str] = []

    black_proc = run_tool(
        [
            python_bin,
            "-m",
            "black",
            "--check",
            "src",
            "tests",
            "start.py",
            "quality",
            "deployment/scoped_env.py",
        ]
    )
    if black_proc.returncode != 0:
        err_text = f"{black_proc.stdout.strip()}\n{black_proc.stderr.strip()}".strip()
        errors.append(f"[black] Форматирование не соответствует black:\n{err_text}")

    local_il = Path(python_bin).parent / "lint-imports"
    il_bin = str(local_il) if local_il.exists() else shutil.which("lint-imports")
    if not il_bin:
        errors.append("[import-linter] Не найден бинарник lint-imports")
    else:
        il_proc = run_tool([il_bin])
        if il_proc.returncode != 0:
            out_text = f"{il_proc.stdout.strip()}\n{il_proc.stderr.strip()}"
            errors.append(f"[import-linter] Нарушены границы слоёв:\n{out_text}")

    for cycle in find_import_cycles():
        errors.append(f"[cycles] Обнаружен цикл импортов: {' -> '.join(cycle)}")

    for missing in collect_missing_route_tests():
        errors.append(f"[route-tests] Отсутствует e2e-тест: {missing}")

    return errors


def main() -> int:
    """Точка входа Quality Gate.

    Returns:
        Код завершения процесса: 0 при успехе, 1 при наличии нарушений.
    """
    python_bin = sys.executable

    try:
        all_errors = list(check_strict_tools(python_bin))
        for section, findings in (
            ("ruff", collect_ruff_findings(python_bin)),
            ("mypy", collect_mypy_findings(python_bin)),
            ("vulture", collect_vulture_findings(python_bin)),
            ("suppressions", collect_suppression_findings()),
        ):
            for item in findings:
                all_errors.append(f"[{section}] {item.detail}")
    except (
        RuntimeError,
        SyntaxError,
        tokenize.TokenError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"QUALITY GATE ERROR: {exc}", file=sys.stderr)
        return 1

    if all_errors:
        print("QUALITY GATE FAILED: обнаружены нарушения:", file=sys.stderr)
        for err in all_errors:
            print(f"  * {err}", file=sys.stderr)
        return 1

    print(
        "QUALITY GATE PASSED: все проверки (black, ruff, mypy, import-linter, "
        "vulture, циклы, тесты маршрутов) пройдены."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
