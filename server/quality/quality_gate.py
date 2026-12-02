"""
Детерминированный Quality Gate для server/: запускает проверки стиля, типизации,
архитектурных границ, мёртвого кода, лимитов и циклов, сравнивая результат с baseline.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import shutil
import sys
import tokenize

from concurrency_checks import collect_concurrency_findings
from cycle_check import find_import_cycles
from quality_checks import (
    MAX_FILE_LINES,
    SERVER_ROOT,
    Finding,
    collect_file_size_findings,
    collect_missing_route_tests,
    collect_mypy_findings,
    collect_ruff_findings,
    collect_suppression_findings,
    collect_vulture_findings,
    run_tool,
)
from weak_test_checks import collect_weak_test_findings

BASELINE_PATH = SERVER_ROOT / "quality" / "quality_baseline.json"


def findings_to_counts(findings: list[Finding]) -> dict[str, dict[str, int]]:
    """Группирует нарушения в словарь `{file: {code: count}}` для baseline.

    Args:
        findings: список нарушений.

    Returns:
        Словарь счётчиков по файлам и кодам.
    """
    grouped: dict[str, Counter[str]] = defaultdict(Counter)
    for item in findings:
        grouped[item.file][item.code] += 1
    return {f: dict(sorted(c.items())) for f, c in sorted(grouped.items())}


def compare_counts(
    section: str,
    findings: list[Finding],
    baseline_counts: dict[str, dict[str, int]],
) -> tuple[list[str], list[str]]:
    """Сравнивает текущие нарушения с baseline-счётчиками.

    Args:
        section: название проверки для отчёта.
        findings: текущие нарушения.
        baseline_counts: зафиксированные в baseline счётчики.

    Returns:
        Кортеж `(errors, improvements)`: новые/выросшие нарушения и улучшения.
    """
    current = findings_to_counts(findings)
    errors: list[str] = []
    improvements: list[str] = []

    for item in findings:
        # Для самих скриптов Quality Gate долг в baseline не допускается.
        allowed = (
            0
            if item.file.startswith("quality/")
            else baseline_counts.get(item.file, {}).get(item.code, 0)
        )
        actual = current[item.file][item.code]
        if actual > allowed:
            errors.append(
                f"[{section}] {item.detail} (текущих={actual}, baseline={allowed})"
            )

    for file_path, codes in baseline_counts.items():
        for code, old_cnt in codes.items():
            new_cnt = current.get(file_path, {}).get(code, 0)
            if new_cnt < old_cnt:
                improvements.append(
                    f"[{section}] {file_path} [{code}]: {old_cnt} -> {new_cnt}"
                )

    return errors, improvements


def compare_file_sizes(
    oversized: dict[str, int],
    baseline_sizes: dict[str, int],
) -> tuple[list[str], list[str]]:
    """Проверяет лимиты размера файлов относительно baseline.

    Args:
        oversized: текущие файлы сверх `MAX_FILE_LINES`.
        baseline_sizes: зафиксированные размеры legacy-файлов.

    Returns:
        Кортеж `(errors, improvements)`.
    """
    errors: list[str] = []
    improvements: list[str] = []
    for file_path, line_count in sorted(oversized.items()):
        allowed = (
            MAX_FILE_LINES
            if file_path.startswith("quality/")
            else baseline_sizes.get(file_path, MAX_FILE_LINES)
        )
        if line_count > allowed:
            errors.append(
                f"[file-size] {file_path}: {line_count} строк "
                f"(лимит/baseline={allowed})"
            )
    for file_path, old_lines in sorted(baseline_sizes.items()):
        new_lines = oversized.get(file_path, 0)
        if new_lines == 0:
            improvements.append(
                f"[file-size] {file_path}: {old_lines} -> <= {MAX_FILE_LINES} строк"
            )
        elif new_lines < old_lines:
            improvements.append(
                f"[file-size] {file_path}: {old_lines} -> {new_lines} строк"
            )
    return errors, improvements


def check_strict_tools(python_bin: str) -> list[str]:
    """Запускает проверки, не допускающие baseline: black, import-linter и циклы.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Список ошибок (пустой при успехе).
    """
    errors: list[str] = []

    black_proc = run_tool(
        [python_bin, "-m", "black", "--check", "src", "tests", "start.py", "quality"]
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

    for weak in collect_weak_test_findings():
        errors.append(f"[weak-tests] {weak}")

    for finding in collect_concurrency_findings():
        errors.append(f"[db-concurrency] {finding}")

    return errors


def _read_baseline_section(
    raw_data: dict[str, object],
    key: str,
) -> dict[str, dict[str, int]]:
    """Безопасно извлекает секцию счётчиков из baseline JSON.

    Args:
        raw_data: распарсенный JSON baseline.
        key: имя секции (`ruff`, `mypy`, `vulture`, `suppressions`).

    Returns:
        Типизированный словарь `{file: {code: count}}`.
    """
    raw_section = raw_data.get(key)
    if not isinstance(raw_section, dict):
        return {}
    result: dict[str, dict[str, int]] = {}
    for file_key, codes in raw_section.items():
        if isinstance(file_key, str) and isinstance(codes, dict):
            result[file_key] = {
                str(k): int(v) for k, v in codes.items() if isinstance(v, int)
            }
    return result


def _read_baseline_sizes(raw_data: dict[str, object]) -> dict[str, int]:
    """Безопасно извлекает секцию `file_sizes` из baseline JSON.

    Args:
        raw_data: распарсенный JSON baseline.

    Returns:
        Словарь `{file: line_count}`.
    """
    raw_sizes = raw_data.get("file_sizes")
    if not isinstance(raw_sizes, dict):
        return {}
    return {str(k): int(v) for k, v in raw_sizes.items() if isinstance(v, int)}


def _write_baseline(
    strict_errors: list[str],
    ruff_findings: list[Finding],
    mypy_findings: list[Finding],
    vulture_findings: list[Finding],
    oversized: dict[str, int],
    suppressions: list[Finding],
) -> int:
    """Сохраняет текущий снимок долга в `BASELINE_PATH`.

    Args:
        strict_errors: ошибки строгих проверок (black, import-linter, циклы).
        ruff_findings: находки ruff.
        mypy_findings: ошибки mypy.
        vulture_findings: находки vulture.
        oversized: файлы сверх лимита строк.
        suppressions: найденные директивы подавления.

    Returns:
        Код завершения: 0 при успехе, 1 при наличии `strict_errors`.
    """
    script_errors = [
        item.detail
        for item in (*ruff_findings, *mypy_findings, *vulture_findings, *suppressions)
        if item.file.startswith("quality/")
    ] + [
        f"{path}: {cnt} строк (> {MAX_FILE_LINES})"
        for path, cnt in oversized.items()
        if path.startswith("quality/")
    ]
    if strict_errors or script_errors:
        print(
            "Невозможно записать baseline при ошибках strict-проверок или quality/:",
            file=sys.stderr,
        )
        for err in (*strict_errors, *script_errors):
            print(err, file=sys.stderr)
        return 1
    baseline = {
        "max_file_lines": MAX_FILE_LINES,
        "ruff": findings_to_counts(ruff_findings),
        "mypy": findings_to_counts(mypy_findings),
        "vulture": findings_to_counts(vulture_findings),
        "file_sizes": oversized,
        "suppressions": findings_to_counts(suppressions),
    }
    BASELINE_PATH.write_text(
        json.dumps(baseline, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Baseline сохранён в {BASELINE_PATH.relative_to(SERVER_ROOT)}")
    return 0


def _load_baseline() -> dict[str, object] | None:
    """Читает и валидирует JSON baseline.

    Args:
        Нет.

    Returns:
        Словарь с данными baseline, либо `None` при ошибке чтения/формата.
    """
    if not BASELINE_PATH.exists():
        print(f"ОШИБКА: не найден baseline-файл {BASELINE_PATH}", file=sys.stderr)
        return None
    try:
        raw_loaded: object = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ОШИБКА: повреждён baseline {BASELINE_PATH}: {exc}", file=sys.stderr)
        return None
    if not isinstance(raw_loaded, dict):
        print(f"ОШИБКА: неверный формат baseline {BASELINE_PATH}", file=sys.stderr)
        return None
    return raw_loaded


def main() -> int:
    """Точка входа Quality Gate.

    Args:
        Нет (аргументы читаются из `sys.argv`).

    Returns:
        Код завершения процесса: 0 при успехе, 1 при наличии нарушений.
    """
    parser = argparse.ArgumentParser(
        description="Quality Gate для DailyTeleFrog server/"
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Перезаписать quality/quality_baseline.json текущим состоянием долга.",
    )
    args = parser.parse_args()
    python_bin = sys.executable

    try:
        strict_errors = check_strict_tools(python_bin)
        ruff_findings = collect_ruff_findings(python_bin)
        mypy_findings = collect_mypy_findings(python_bin)
        vulture_findings = collect_vulture_findings(python_bin)
        oversized = collect_file_size_findings()
        suppressions = collect_suppression_findings()
    except (
        RuntimeError,
        SyntaxError,
        tokenize.TokenError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"QUALITY GATE ERROR: {exc}", file=sys.stderr)
        return 1

    if args.write_baseline:
        return _write_baseline(
            strict_errors,
            ruff_findings,
            mypy_findings,
            vulture_findings,
            oversized,
            suppressions,
        )

    raw_loaded = _load_baseline()
    if raw_loaded is None:
        return 1

    all_errors = list(strict_errors)
    all_improvements: list[str] = []

    for section, findings in (
        ("ruff", ruff_findings),
        ("mypy", mypy_findings),
        ("vulture", vulture_findings),
        ("suppressions", suppressions),
    ):
        errs, imps = compare_counts(
            section, findings, _read_baseline_section(raw_loaded, section)
        )
        all_errors.extend(errs)
        all_improvements.extend(imps)

    size_errs, size_imps = compare_file_sizes(
        oversized, _read_baseline_sizes(raw_loaded)
    )
    all_errors.extend(size_errs)
    all_improvements.extend(size_imps)

    if all_improvements:
        print(
            "Отлично! Снижен legacy-долг (можно обновить baseline отдельной задачей):"
        )
        for imp in all_improvements:
            print(f"  - {imp}")

    if all_errors:
        print("QUALITY GATE FAILED: обнаружены новые нарушения:", file=sys.stderr)
        for err in all_errors:
            print(f"  * {err}", file=sys.stderr)
        return 1

    print(
        "QUALITY GATE PASSED: все проверки (black, ruff, mypy, import-linter, "
        "vulture, лимиты, циклы) пройдены."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
