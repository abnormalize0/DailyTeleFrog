"""
Guard-скрипт защиты критичных конфигураций, правил агентов и 4 защищённых
категорий тестов (`spec`, `security`, `infra`, `quality`).
Проверяет git diff и падает с ошибкой при несогласованных изменениях.
"""

from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import re
import sys
import tokenize

from guard_checks import (
    _collect_added_line_numbers,
    check_diff_suppressions,
    check_mock_theater,
    check_outside_server_changes,
)
from guard_git import (
    collect_changed_entries,
    collect_rename_destinations,
    get_repo_root_and_prefix,
    parse_allowed_paths,
    read_candidate_sources,
    resolve_diff_ref,
    run_git,
)
from spec_guard import check_approved_specs
from test_approval import (
    PROTECTED_TEST_CATEGORIES,
    check_approved_tests,
    classify_test_category,
    is_protected_test_file,
)

PROTECTED_EXACT = {
    "pyproject.toml",
    "Makefile",
    "AGENTS.md",
    "ARCH_INVARIANTS.md",
    ".gitignore",
    "deployment/requirements-dev.txt",
    "tests/helpers.py",
    "src/tests/db_guard.py",
}

PROTECTED_PREFIXES = (
    ".agents/",
    "quality/",
)

CONFTEST_RE = re.compile(r"^(?:(?:src|tests)(?:/[^/]+)*|)/?conftest\.py$")
# Ловим маркеры пропуска и на декораторах (@pytest.mark.skip), и на уровне модуля
# (pytestmark = pytest.mark.skip / [pytest.mark.skipif(...)] / mark.xfail), а также
# прямые вызовы pytest.skip/xfail/importorskip и их импорты.
SKIP_OR_XFAIL_RE = re.compile(
    r"(?:\b(?:pytest\.)?mark\.(?:skip|skipif|xfail)\b"
    r"|\bpytest\.(?:skip|xfail|importorskip)\("
    r"|\bfrom\s+pytest\s+import\b.*\b(?:skip|xfail|importorskip)\b)"
)


def is_protected_file(rel_path: str) -> bool:
    """Проверяет, относится ли файл к защищённым конфигам, правилам или conftest.

    Тестовые файлы из `quality/tests/` защищаются как категория тестов `quality`
    (через `approved_tests.json`), а не как конфиг, чтобы дописывание новых
    тестов в `quality/tests/` не требовало `ALLOW_PROTECTED_PATHS`.

    Args:
        rel_path: путь файла относительно `server/`.

    Returns:
        `True`, если файл защищён как конфиг/скрипт/хелпер.
    """
    if rel_path in PROTECTED_EXACT:
        return True
    if rel_path == "conftest.py" or rel_path.endswith("/conftest.py"):
        return True
    if rel_path.startswith("quality/tests/") and rel_path.endswith(".py"):
        return False
    return any(rel_path.startswith(pref) for pref in PROTECTED_PREFIXES)


def is_existing_test_file(rel_path: str) -> bool:
    """Проверяет, является ли файл тестом или тестовой инфраструктурой.

    Покрывает все 5 категорий тестов (`tests/**`, `src/**/tests/**`,
    `quality/tests/**`), а также `conftest.py` и `tests/helpers.py`.

    Args:
        rel_path: путь файла относительно `server/`.

    Returns:
        `True`, если файл подлежит тестовым проверкам (skip/xfail, моки, категории).
    """
    if classify_test_category(rel_path) is not None:
        return True
    if rel_path == "tests/helpers.py":
        return True
    return rel_path == "conftest.py" or rel_path.endswith("/conftest.py")


_MASKED_TOKEN_TYPES = frozenset(
    t
    for t in (
        tokenize.STRING,
        tokenize.COMMENT,
        getattr(tokenize, "FSTRING_MIDDLE", None),
    )
    if isinstance(t, int)
)


def _strip_strings_and_comments(source: str) -> list[str]:
    """Заменяет строковые литералы и комментарии пробелами с сохранением номеров строк.

    Позволяет проверять `SKIP_OR_XFAIL_RE` во всех 5 категориях тестов (включая
    `quality/tests/` со строковыми фикстурами `@pytest.mark.skip`) без ложных
    срабатываний на текст внутри строк и комментариев.
    """
    raw_lines = source.splitlines()
    masked = [list(line) for line in raw_lines]
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type not in _MASKED_TOKEN_TYPES:
                continue
            start_line, start_col = tok.start
            end_line, end_col = tok.end
            for lineno in range(start_line, end_line + 1):
                if not (1 <= lineno <= len(masked)):
                    continue
                row = masked[lineno - 1]
                lo = start_col if lineno == start_line else 0
                hi = end_col if lineno == end_line else len(row)
                for col in range(max(0, lo), min(len(row), hi)):
                    row[col] = " "
    except (tokenize.TokenError, IndentationError):
        return raw_lines
    return ["".join(row) for row in masked]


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
    # Проверяем и staged-индекс, и working tree относительно единого ref
    # (в том числе в режиме --base <ref>), чтобы staged-only правки не терялись.
    target = repo_root / git_path
    wt_source = target.read_text(encoding="utf-8") if target.is_file() else None
    staged_proc = run_git(["show", f":{git_path}"], repo_root)
    staged_source = staged_proc.stdout if staged_proc.returncode == 0 else None

    cmds: tuple[tuple[list[str], str | None], ...] = (
        (["diff", "-U0", "--cached", ref, "--", git_path], staged_source),
        (["diff", "-U0", ref, "--", git_path], wt_source),
    )
    skip_reasons: list[str] = []
    edit_reasons: list[str] = []
    category = classify_test_category(rel_path) or "protected"
    for cmd, source in cmds:
        proc = run_git(cmd, repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git diff failed for {rel_path}: {proc.stderr.strip()}")
        added_lines = _collect_added_line_numbers(proc.stdout)
        if added_lines and source is not None:
            masked_lines = _strip_strings_and_comments(source)
            raw_lines = source.splitlines()
            for lineno in sorted(added_lines):
                if 1 <= lineno <= len(masked_lines) and SKIP_OR_XFAIL_RE.search(
                    masked_lines[lineno - 1]
                ):
                    skip_reasons.append(
                        f"добавлен skip/xfail в {rel_path}: "
                        f"{raw_lines[lineno - 1].strip()}"
                    )
        for line in proc.stdout.splitlines():
            if (
                line.startswith("-")
                and not line.startswith("--- ")
                and line[1:].strip()
            ):
                edit_reasons.append(
                    f"изменена или удалена строка защищённого теста [{category}] "
                    f"в {rel_path}: {line[1:].strip()}"
                )
    return list(dict.fromkeys(skip_reasons)), list(dict.fromkeys(edit_reasons))


def _check_new_test_skips(
    repo_root: Path, prefix: str, rel_path: str, status: str
) -> list[str]:
    """Проверяет новый тестовый файл на наличие skip/xfail.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        rel_path: путь файла относительно `server/`.
        status: статус изменения файла.

    Returns:
        Список нарушений, если в новом тесте найден skip/xfail.
    """
    reasons: list[str] = []
    for source in read_candidate_sources(repo_root, prefix, rel_path, status):
        masked_lines = _strip_strings_and_comments(source)
        raw_lines = source.splitlines()
        for idx, line in enumerate(masked_lines, start=1):
            if SKIP_OR_XFAIL_RE.search(line):
                reasons.append(
                    f"добавлен skip/xfail в новом тесте {rel_path}:{idx}: "
                    f"{raw_lines[idx - 1].strip()}"
                )
    return list(dict.fromkeys(reasons))


def _check_test_entry(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    status: str,
    base_ref: str | None,
    approved_tests: set[str],
    rename_destinations: dict[str, str],
) -> tuple[list[str], list[str]]:
    """Проверяет изменения в одном тестовом файле по двухуровневой политике.

    - Группы 1–4 (`spec`, `security`, `infra`, `quality`): правка существующих
      строк, удаление и переименование разрешены только при наличии коммита
      `approved_tests.json` (для `R` проверяется исходный путь).
    - Группа 5 (`internal`, `src/**/tests/`): правки/удаления свободны.
    - Во всех 5 группах (включая `quality/tests/`) действуют безусловные запреты
      на `skip`/`xfail` и моки внутренних модулей (`src`/`sqlalchemy`/`flask`).
    """
    violations: list[str] = []
    markers: list[str] = []
    category = classify_test_category(rel_path)
    protected_test = category in PROTECTED_TEST_CATEGORIES

    if status != "D":
        mock_errs, markers = check_mock_theater(repo_root, prefix, rel_path, status)
        violations.extend(mock_errs)

    if status in ("A", "?", "R"):
        violations.extend(_check_new_test_skips(repo_root, prefix, rel_path, status))

    if status == "D":
        if protected_test and rel_path not in approved_tests:
            violations.append(
                f"Удалён защищённый тест [{category}] без approved_tests.json "
                f"({status}): {rel_path}"
            )
    elif status == "R":
        # Для переименования `old -> new` git diff отдаёт обе стороны со статусом R:
        # наличие одобрения проверяется на исходном пути (`old`), не являющемся
        # получателем (`new`) в `rename_destinations`.
        if (
            rel_path not in rename_destinations
            and protected_test
            and rel_path not in approved_tests
        ):
            violations.append(
                f"Переименован или перемещён защищённый тест [{category}] "
                f"без approved_tests.json ({status}): {rel_path}"
            )
    elif status not in ("A", "?"):
        skip_errs, edit_errs = inspect_test_diff(repo_root, prefix, rel_path, base_ref)
        violations.extend(skip_errs)
        if protected_test and rel_path not in approved_tests:
            violations.extend(edit_errs)
    return violations, markers


def find_guard_report(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
    allowed_protected: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Проверяет все изменения на нарушение защиты конфигов, тестов и границ.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.
        allowed_protected: белый список разрешённых защищённых конфигов/скриптов.

    Returns:
        Кортеж `(violations, external_markers)`.
    """
    protected_allow = allowed_protected or set()
    violations: list[str] = check_outside_server_changes(repo_root, prefix, base_ref)
    violations.extend(check_approved_specs(repo_root, prefix, protected_allow))
    test_approval_violations, approved_tests = check_approved_tests(
        repo_root, prefix, base_ref
    )
    violations.extend(test_approval_violations)
    rename_destinations = collect_rename_destinations(repo_root, prefix, base_ref)

    external_markers: list[str] = []
    for status, rel_path in collect_changed_entries(repo_root, prefix, base_ref):
        if is_protected_file(rel_path) and rel_path not in protected_allow:
            violations.append(f"Затронут защищённый файл ({status}): {rel_path}")
        violations.extend(
            check_diff_suppressions(repo_root, prefix, rel_path, status, base_ref)
        )
        if is_existing_test_file(rel_path):
            test_errs, markers = _check_test_entry(
                repo_root,
                prefix,
                rel_path,
                status,
                base_ref,
                approved_tests,
                rename_destinations,
            )
            violations.extend(test_errs)
            external_markers.extend(markers)
    return list(dict.fromkeys(violations)), list(dict.fromkeys(external_markers))


def find_guard_violations(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
    allowed_protected: set[str] | None = None,
) -> list[str]:
    """Проверяет изменения на нарушение защиты конфигов и тестов.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        base_ref: базовая ссылка или `None`.
        allowed_protected: белый список разрешённых защищённых файлов.

    Returns:
        Список строковых описаний нарушений.
    """
    violations, _ = find_guard_report(
        repo_root,
        prefix,
        base_ref,
        allowed_protected=allowed_protected,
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
            "Используйте ALLOW_PROTECTED_PATHS для конфигов/правил и "
            "make approve-test-change (approved_tests.json) для защищённых тестов.",
            file=sys.stderr,
        )
        return 1
    if os.getenv("ALLOW_TEST_CHANGES_PATHS", "").strip():
        print(
            "GUARD ERROR: env-флаг ALLOW_TEST_CHANGES_PATHS удалён. "
            "Для правки защищённых тестов групп 1–4 используйте Human Gate: "
            "make approve-test-change CHANGE=<slug> FILE=<path> REASON='<причина>' "
            "с коммитом approved_tests.json пользователем.",
            file=sys.stderr,
        )
        return 1

    parser = argparse.ArgumentParser(
        description="Защита конфигов и защищённых категорий тестов 1–4"
    )
    parser.add_argument(
        "--base", default=None, help="Базовый git ref (default: merge-base/HEAD)"
    )
    parser.add_argument(
        "--allow-protected-path",
        action="append",
        default=[],
        help=(
            "Разрешить правку конкретного защищённого конфига/скрипта "
            "(относительно server/)"
        ),
    )
    args = parser.parse_args()

    try:
        repo_root, prefix = get_repo_root_and_prefix()
        allowed_protected = parse_allowed_paths(
            os.getenv("ALLOW_PROTECTED_PATHS", ""),
            args.allow_protected_path,
            prefix,
        )
        violations, external_markers = find_guard_report(
            repo_root,
            prefix,
            args.base,
            allowed_protected=allowed_protected,
        )
    except RuntimeError as exc:
        print(f"GUARD ERROR: {exc}", file=sys.stderr)
        return 1

    if external_markers:
        print("GUARD INFO: найденные маркеры внешних моков:")
        for marker in external_markers:
            print(f"  * {marker}")

    if not violations:
        print(
            "GUARD PASSED: защищённые конфиги, правила и тесты групп 1–4 не нарушены."
        )
        return 0

    print(
        "GUARD BLOCKED: запрещённые изменения конфигов или защищённых тестов:",
        file=sys.stderr,
    )
    for item in violations:
        print(f"  * {item}", file=sys.stderr)
    print(
        "Для конфигов/правил укажите конкретные файлы в ALLOW_PROTECTED_PATHS; "
        "для защищённых тестов групп 1–4 пользователь должен зафиксировать "
        "approved_tests.json через make approve-test-change.",
        file=sys.stderr,
    )
    return 1


__all__ = [
    "CONFTEST_RE",
    "PROTECTED_EXACT",
    "PROTECTED_PREFIXES",
    "SKIP_OR_XFAIL_RE",
    "classify_test_category",
    "find_guard_report",
    "find_guard_violations",
    "inspect_test_diff",
    "is_existing_test_file",
    "is_protected_file",
    "is_protected_test_file",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
