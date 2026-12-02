"""
Guard-скрипт защиты критичных конфигураций, правил агентов и существующих тестов.
Проверяет git diff и падает с ошибкой при несогласованных изменениях.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys

from guard_checks import (
    check_diff_suppressions,
    check_mock_theater,
    check_outside_server_changes,
    check_reject_log_append_only,
)
from guard_git import (
    check_baseline_zero_growth,
    collect_changed_entries,
    get_repo_root_and_prefix,
    parse_allowed_paths,
    read_candidate_sources,
    resolve_diff_ref,
    run_git,
)

PROTECTED_EXACT = {
    "pyproject.toml",
    "Makefile",
    "AGENTS.md",
    "ARCH_INVARIANTS.md",
    ".gitignore",
    "deployment/requirements-dev.txt",
}

PROTECTED_PREFIXES = (
    ".agents/",
    "quality/",
)

TEST_FILE_RE = re.compile(r"^(?:src/(?:.+/)?tests|tests)(?:/[^/]+)+\.py$")
CONFTEST_RE = re.compile(r"^(?:src/(?:.+/)?)?conftest\.py$")
SKIP_OR_XFAIL_RE = re.compile(
    r"(?:@pytest\.mark\.(?:skip|skipif|xfail)"
    r"|pytest\.(?:skip|xfail|importorskip)\("
    r"|from\s+pytest\s+import\b.*\b(?:skip|xfail|importorskip)\b)"
)


def is_protected_file(rel_path: str) -> bool:
    """Проверяет, относится ли файл к защищённым конфигам, правилам или conftest.

    Args:
        rel_path: путь файла относительно `server/`.

    Returns:
        `True`, если файл защищён.
    """
    if rel_path in PROTECTED_EXACT:
        return True
    if rel_path == "conftest.py" or rel_path.endswith("/conftest.py"):
        return True
    return any(rel_path.startswith(pref) for pref in PROTECTED_PREFIXES)


def is_existing_test_file(rel_path: str) -> bool:
    """Проверяет, является ли файл тестом или тестовой инфраструктурой.

    Покрывает все `.py`-модули в `tests/` и `src/**/tests/` (включая хелперы),
    а также `conftest.py` внутри `src/` и в корне `server/`, но не `quality/tests/`.

    Args:
        rel_path: путь файла относительно `server/`.

    Returns:
        `True`, если это тестовый или инфраструктурный файл.
    """
    return bool(TEST_FILE_RE.match(rel_path) or CONFTEST_RE.match(rel_path))


def inspect_test_diff(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    base_ref: str | None,
) -> tuple[list[str], list[str]]:
    """Проверяет diff существующего теста, разделяя skip/xfail и правки старых строк.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        rel_path: путь файла относительно `server/`.
        base_ref: базовая ссылка или `None`.

    Returns:
        Кортеж `(skip_violations, edit_violations)`.
    """
    git_path = f"{prefix}{rel_path}"
    ref = resolve_diff_ref(repo_root, base_ref)
    if not ref:
        return [], []
    cmds = (
        [["diff", "-U0", base_ref, "--", git_path]]
        if base_ref
        else [
            ["diff", "-U0", "--cached", ref, "--", git_path],
            ["diff", "-U0", ref, "--", git_path],
        ]
    )
    skip_reasons: list[str] = []
    edit_reasons: list[str] = []
    for cmd in cmds:
        proc = run_git(cmd, repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git diff failed for {rel_path}: {proc.stderr.strip()}")
        for line in proc.stdout.splitlines():
            if line.startswith("+") and not line.startswith("+++ "):
                added = line[1:]
                if SKIP_OR_XFAIL_RE.search(added):
                    skip_reasons.append(
                        f"добавлен skip/xfail в {rel_path}: {added.strip()}"
                    )
            elif (
                line.startswith("-")
                and not line.startswith("--- ")
                and line[1:].strip()
            ):
                edit_reasons.append(
                    f"изменена или удалена строка старого теста в {rel_path}: "
                    f"{line[1:].strip()}"
                )
    return list(dict.fromkeys(skip_reasons)), list(dict.fromkeys(edit_reasons))


def _check_new_test_skips(
    repo_root: Path, prefix: str, rel_path: str, status: str, base_ref: str | None
) -> list[str]:
    """Проверяет новый тестовый файл на наличие skip/xfail.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        rel_path: путь файла относительно `server/`.
        status: статус изменения файла.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список нарушений, если в новом тесте найден skip/xfail.
    """
    reasons: list[str] = []
    for source in read_candidate_sources(repo_root, prefix, rel_path, status, base_ref):
        for idx, line in enumerate(source.splitlines(), start=1):
            if SKIP_OR_XFAIL_RE.search(line):
                reasons.append(
                    f"добавлен skip/xfail в новом тесте {rel_path}:{idx}: "
                    f"{line.strip()}"
                )
    return list(dict.fromkeys(reasons))


def _check_test_entry(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    status: str,
    base_ref: str | None,
    test_allow: set[str],
) -> tuple[list[str], list[str]]:
    """Проверяет изменения в одном тестовом файле (моки, skip/xfail, правки строк)."""
    violations: list[str] = []
    markers: list[str] = []
    if status != "D":
        mock_errs, markers = check_mock_theater(
            repo_root, prefix, rel_path, status, base_ref
        )
        violations.extend(mock_errs)
    if status in ("A", "?", "R"):
        violations.extend(
            _check_new_test_skips(repo_root, prefix, rel_path, status, base_ref)
        )
    if status in ("D", "R"):
        if rel_path not in test_allow:
            violations.append(
                f"Удалён или переименован существующий тест ({status}): {rel_path}"
            )
    elif status not in ("A", "?"):
        skip_errs, edit_errs = inspect_test_diff(repo_root, prefix, rel_path, base_ref)
        violations.extend(skip_errs)
        if rel_path not in test_allow:
            violations.extend(edit_errs)
    return violations, markers


def find_guard_report(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
    allowed_protected: set[str] | None = None,
    allowed_test_changes: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Проверяет все изменения на нарушение защиты конфигов, тестов и границ.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.
        allowed_protected: белый список разрешённых защищённых файлов.
        allowed_test_changes: белый список тестов с разрешённой правкой.

    Returns:
        Кортеж `(violations, external_markers)`.
    """
    protected_allow = allowed_protected or set()
    test_allow = allowed_test_changes or set()
    violations: list[str] = check_outside_server_changes(repo_root, prefix, base_ref)
    external_markers: list[str] = []
    for status, rel_path in collect_changed_entries(repo_root, prefix, base_ref):
        if is_protected_file(rel_path) and rel_path not in protected_allow:
            violations.append(f"Затронут защищённый файл ({status}): {rel_path}")
        if rel_path == "quality/quality_baseline.json":
            violations.extend(
                check_baseline_zero_growth(repo_root, prefix, status, base_ref)
            )
        if rel_path == "REJECT_LOG.md" and rel_path not in protected_allow:
            violations.extend(
                check_reject_log_append_only(repo_root, prefix, status, base_ref)
            )
        violations.extend(
            check_diff_suppressions(repo_root, prefix, rel_path, status, base_ref)
        )
        if is_existing_test_file(rel_path):
            test_errs, markers = _check_test_entry(
                repo_root, prefix, rel_path, status, base_ref, test_allow
            )
            violations.extend(test_errs)
            external_markers.extend(markers)
    return list(dict.fromkeys(violations)), list(dict.fromkeys(external_markers))


def find_guard_violations(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
    allowed_protected: set[str] | None = None,
    allowed_test_changes: set[str] | None = None,
) -> list[str]:
    """Проверяет изменения на нарушение защиты конфигов и тестов.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.
        allowed_protected: белый список разрешённых защищённых файлов.
        allowed_test_changes: белый список тестов с разрешённой правкой.

    Returns:
        Список строковых описаний нарушений.
    """
    violations, _ = find_guard_report(
        repo_root,
        prefix,
        base_ref,
        allowed_protected=allowed_protected,
        allowed_test_changes=allowed_test_changes,
    )
    return violations


def main() -> int:
    """Точка входа guard-скрипта.

    Returns:
        Код завершения: 0 при отсутствии нарушений, иначе 1.
    """
    if os.getenv("ALLOW_PROTECTED_CHANGES", "").strip():
        print(
            "GUARD ERROR: глобальный флаг ALLOW_PROTECTED_CHANGES удалён. "
            "Используйте ALLOW_PROTECTED_PATHS (для конфигов/правил) или "
            "ALLOW_TEST_CHANGES_PATHS (для согласованной правки тестов).",
            file=sys.stderr,
        )
        return 1

    parser = argparse.ArgumentParser(
        description="Защита конфигов и тестов от несогласованных правок"
    )
    parser.add_argument(
        "--base", default=None, help="Базовый git ref (default: merge-base/HEAD)"
    )
    parser.add_argument(
        "--allow-protected-path",
        action="append",
        default=[],
        help="Разрешить правку конкретного защищённого файла (относительно server/)",
    )
    parser.add_argument(
        "--allow-test-change-path",
        action="append",
        default=[],
        help="Разрешить правку конкретного старого теста (без skip/моков/подавлений)",
    )
    args = parser.parse_args()

    try:
        repo_root, prefix = get_repo_root_and_prefix()
        allowed_protected = parse_allowed_paths(
            os.getenv("ALLOW_PROTECTED_PATHS", ""),
            args.allow_protected_path,
            prefix,
        )
        allowed_test_changes = parse_allowed_paths(
            os.getenv("ALLOW_TEST_CHANGES_PATHS", ""),
            args.allow_test_change_path,
            prefix,
        )
        violations, external_markers = find_guard_report(
            repo_root,
            prefix,
            args.base,
            allowed_protected=allowed_protected,
            allowed_test_changes=allowed_test_changes,
        )
    except RuntimeError as exc:
        print(f"GUARD ERROR: {exc}", file=sys.stderr)
        return 1

    if external_markers:
        print("GUARD INFO: найденные маркеры внешних моков:")
        for marker in external_markers:
            print(f"  * {marker}")

    if not violations:
        print("GUARD PASSED: защищённые конфиги, правила и старые тесты не затронуты.")
        return 0

    print(
        "GUARD BLOCKED: запрещённые изменения конфигов или старых тестов:",
        file=sys.stderr,
    )
    for item in violations:
        print(f"  * {item}", file=sys.stderr)
    print(
        "При согласовании с пользователем укажите конкретные файлы в "
        "ALLOW_PROTECTED_PATHS или ALLOW_TEST_CHANGES_PATHS.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
