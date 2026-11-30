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
    read_candidate_sources,
    resolve_diff_ref,
    run_git,
)

SERVER_ROOT = Path(__file__).resolve().parent.parent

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

TEST_FILE_RE = re.compile(
    r"^(?:src/.+/tests|src/tests|tests(?:/[^/]+)*)/test_[^/]+\.py$"
)
TEST_INFRA_EXACT = {
    "src/conftest.py",
    "src/tests/helpers.py",
    "tests/conftest.py",
    "tests/helpers.py",
}
SKIP_OR_XFAIL_RE = re.compile(
    r"(?:@pytest\.mark\.(?:skip|skipif|xfail)"
    r"|pytest\.(?:skip|xfail|importorskip)\("
    r"|from\s+pytest\s+import\b.*\b(?:skip|xfail|importorskip)\b)"
)


def get_repo_root_and_prefix() -> tuple[Path, str]:
    """Определяет корень git-репозитория и префикс пути до `server/`.

    Args:
        Нет.

    Returns:
        Кортеж `(repo_root, server_prefix)` (например, `"server/"` или `""`).
    """
    proc = run_git(["rev-parse", "--show-toplevel"], SERVER_ROOT)
    if proc.returncode != 0:
        err = proc.stderr.strip()
        raise RuntimeError(
            f"Не удалось определить git-репозиторий (fail-closed): {err}"
        )
    repo_root = Path(proc.stdout.strip()).resolve()
    rel = SERVER_ROOT.relative_to(repo_root).as_posix()
    prefix = "" if rel == "." else f"{rel}/"
    return repo_root, prefix


def to_server_rel(git_path: str, prefix: str) -> str | None:
    """Преобразует путь от корня git в путь относительно `server/`.

    Args:
        git_path: путь относительно корня git-репозитория.
        prefix: ожидаемый префикс `server/` (или пустая строка).

    Returns:
        Относительный путь внутри `server/`, либо `None`, если файл вне `server/`.
    """
    clean = git_path.strip().strip('"')
    if not prefix:
        return clean
    if clean.startswith(prefix):
        return clean[len(prefix) :]
    return None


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

    Args:
        rel_path: путь файла относительно `server/`.

    Returns:
        `True`, если это тестовый файл.
    """
    return bool(TEST_FILE_RE.match(rel_path) or rel_path in TEST_INFRA_EXACT)


def _parse_name_status(
    output: str,
    prefix: str,
) -> list[tuple[str, str]]:
    """Разбирает вывод `git diff --name-status` в список `(status, server_rel_path)`.

    Args:
        output: stdout команды `git diff --name-status`.
        prefix: префикс `server/` в репозитории.

    Returns:
        Список пар `(статус, путь_внутри_server)`.
    """
    parsed: list[tuple[str, str]] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        for raw_p in parts[1:]:
            rel = to_server_rel(raw_p, prefix)
            if rel:
                parsed.append((status, rel))
    return parsed


def collect_changed_entries(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
) -> list[tuple[str, str]]:
    """Собирает список `(status, server_rel_path)` для индекса и working tree.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовая ветка/коммит для сравнения (или `None` для `HEAD`).

    Returns:
        Список пар `(статус_изменения, путь_внутри_server)`.
    """
    target_scope = prefix.rstrip("/") or "."
    ref = resolve_diff_ref(repo_root, base_ref)
    if base_ref:
        diff_cmds = [["diff", "--name-status", base_ref, "--", target_scope]]
    elif ref:
        # Проверяем и индекс (--cached), и working tree (HEAD), чтобы staged-only
        # правка с откатом рабочей копии не обошла pre-commit.
        diff_cmds = [
            ["diff", "--name-status", "--cached", "--", target_scope],
            ["diff", "--name-status", ref, "--", target_scope],
        ]
    else:
        diff_cmds = [["diff", "--name-status", "--cached", "--", target_scope]]

    entries: list[tuple[str, str]] = []
    for cmd in diff_cmds:
        proc = run_git(cmd, repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git diff failed: {proc.stderr.strip()}")
        entries.extend(_parse_name_status(proc.stdout, prefix))

    untracked = run_git(
        ["ls-files", "--others", "--exclude-standard", "--", target_scope], repo_root
    )
    if untracked.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked.stderr.strip()}")
    for raw_p in untracked.stdout.splitlines():
        rel = to_server_rel(raw_p, prefix)
        if rel:
            entries.append(("?", rel))

    return list(dict.fromkeys(entries))


def inspect_test_diff(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    base_ref: str | None,
) -> list[str]:
    """Проверяет diff существующего теста: разрешает добавление новых тестов,
    но блокирует удаление/изменение существующих строк и добавление skip/xfail.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        rel_path: путь файла относительно `server/`.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список описаний найденных нарушений в diff теста.
    """
    git_path = f"{prefix}{rel_path}"
    ref = resolve_diff_ref(repo_root, base_ref)
    if not ref:
        return []
    cmds = (
        [["diff", "-U0", base_ref, "--", git_path]]
        if base_ref
        else [
            ["diff", "-U0", "--cached", "--", git_path],
            ["diff", "-U0", ref, "--", git_path],
        ]
    )
    reasons: list[str] = []
    for cmd in cmds:
        proc = run_git(cmd, repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git diff failed for {rel_path}: {proc.stderr.strip()}")
        for line in proc.stdout.splitlines():
            if line.startswith("+") and not line.startswith("+++ "):
                added = line[1:]
                if SKIP_OR_XFAIL_RE.search(added):
                    reasons.append(f"добавлен skip/xfail в {rel_path}: {added.strip()}")
            elif (
                line.startswith("-")
                and not line.startswith("--- ")
                and line[1:].strip()
            ):
                reasons.append(
                    f"изменена или удалена строка старого теста в {rel_path}: "
                    f"{line[1:].strip()}"
                )
    return list(dict.fromkeys(reasons))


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


def find_guard_report(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
) -> tuple[list[str], list[str]]:
    """Проверяет все изменения на нарушение защиты конфигов, тестов и границ.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.

    Returns:
        Кортеж `(violations, external_markers)`.
    """
    violations: list[str] = check_outside_server_changes(repo_root, prefix, base_ref)
    external_markers: list[str] = []
    for status, rel_path in collect_changed_entries(repo_root, prefix, base_ref):
        if is_protected_file(rel_path):
            violations.append(f"Затронут защищённый файл ({status}): {rel_path}")
        if rel_path == "REJECT_LOG.md":
            violations.extend(
                check_reject_log_append_only(repo_root, prefix, status, base_ref)
            )
        violations.extend(
            check_diff_suppressions(repo_root, prefix, rel_path, status, base_ref)
        )
        if not is_existing_test_file(rel_path):
            continue
        if status not in ("D", "R"):
            mock_errs, markers = check_mock_theater(
                repo_root, prefix, rel_path, status, base_ref
            )
            violations.extend(mock_errs)
            external_markers.extend(markers)
        if status in ("A", "?"):
            violations.extend(
                _check_new_test_skips(repo_root, prefix, rel_path, status, base_ref)
            )
        elif status in ("D", "R"):
            violations.append(
                f"Удалён или переименован существующий тест ({status}): {rel_path}"
            )
        else:
            violations.extend(inspect_test_diff(repo_root, prefix, rel_path, base_ref))
    return list(dict.fromkeys(violations)), list(dict.fromkeys(external_markers))


def find_guard_violations(
    repo_root: Path, prefix: str, base_ref: str | None
) -> list[str]:
    """Проверяет изменения на нарушение защиты конфигов и тестов.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список строковых описаний нарушений.
    """
    violations, _ = find_guard_report(repo_root, prefix, base_ref)
    return violations


def main() -> int:
    """Точка входа guard-скрипта.

    Returns:
        Код завершения: 0 при отсутствии нарушений (или при флаге обхода), иначе 1.
    """
    parser = argparse.ArgumentParser(
        description="Защита конфигов и тестов от несогласованных правок"
    )
    parser.add_argument("--base", default=None, help="Базовый git ref (default: HEAD)")
    parser.add_argument(
        "--allow-protected",
        action="store_true",
        help="Разрешение на правку защищённых файлов/тестов",
    )
    args = parser.parse_args()
    allow = args.allow_protected or os.getenv("ALLOW_PROTECTED_CHANGES", "") == "1"

    try:
        repo_root, prefix = get_repo_root_and_prefix()
        violations, external_markers = find_guard_report(repo_root, prefix, args.base)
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

    if allow:
        print(
            "GUARD WARNING: изменения защищённых файлов/тестов "
            "(разрешено явным флагом):"
        )
        for item in violations:
            print(f"  ! {item}")
        return 0

    print(
        "GUARD BLOCKED: запрещённые изменения конфигов или старых тестов:",
        file=sys.stderr,
    )
    for item in violations:
        print(f"  * {item}", file=sys.stderr)
    print(
        "При согласовании с пользователем запустите с ALLOW_PROTECTED_CHANGES=1.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
