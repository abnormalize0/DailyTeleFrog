"""
Дополнительные проверки для guard.py: границы директорий, директивы подавления
в diff, запрет «театра моков» в тестах и append-only защита REJECT_LOG.md.
"""

from __future__ import annotations

import ast
import io
from pathlib import Path
import re
import subprocess
import tokenize

from quality_checks import SUPPRESSION_PATTERNS

INTERNAL_PREFIXES = ("src", "sqlalchemy", "flask")
MOCK_CALL_NAMES = frozenset(
    {"patch", "Mock", "MagicMock", "AsyncMock", "create_autospec"}
)
MONKEYPATCH_MOCK_ATTRS = frozenset({"setattr", "delattr"})
EXTERNAL_MOCK_MARKER_RE = re.compile(r"#\s*external-api-mock:\s*(.+)$")
HUNK_ADDED_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Выполняет git-команду в указанной директории.

    Args:
        args: аргументы для git.
        cwd: рабочий каталог.

    Returns:
        Результат `subprocess.run`.
    """
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def resolve_diff_ref(repo_root: Path, base_ref: str | None) -> str | None:
    """Возвращает git ref для сравнения или `None`, если HEAD ещё нет.

    Args:
        repo_root: корень git-репозитория.
        base_ref: явно заданный ref или `None`.

    Returns:
        Строка ref для `git diff` или `None`.
    """
    if base_ref:
        return base_ref
    head_check = run_git(["rev-parse", "--verify", "HEAD"], repo_root)
    return "HEAD" if head_check.returncode == 0 else None


def _collect_diff_cmds(ref: str | None, base_ref: str | None) -> list[list[str]]:
    """Формирует список команд `git diff --name-status`."""
    if base_ref:
        return [["diff", "--name-status", base_ref]]
    if ref:
        return [["diff", "--name-status", "--cached"], ["diff", "--name-status", ref]]
    return [["diff", "--name-status", "--cached"]]


def _scan_diff_cmd_outside(
    repo_root: Path,
    cmd: list[str],
    allowed: tuple[str, ...],
) -> list[str]:
    """Запускает `git diff --name-status` и находит файлы вне `allowed`."""
    proc = run_git(cmd, repo_root)
    if proc.returncode != 0:
        raise RuntimeError(f"git diff failed: {proc.stderr.strip()}")
    violations: list[str] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        for clean in (p.strip().strip('"') for p in parts[1:]):
            if not clean.startswith(allowed):
                violations.append(
                    f"Изменение вне server/, decisions/ и issues/ ({status}): {clean}"
                )
    return violations


def check_outside_server_changes(
    repo_root: Path, prefix: str, base_ref: str | None
) -> list[str]:
    """Проверяет, что изменения находятся внутри `server/`, `decisions/` или `issues/`.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` (или `""`).
        base_ref: базовая ссылка или `None`.

    Returns:
        Список нарушений для файлов вне допустимых директорий.
    """
    if not prefix:
        return []
    allowed = (prefix, "decisions/", "issues/")
    ref = resolve_diff_ref(repo_root, base_ref)
    violations: list[str] = []
    for cmd in _collect_diff_cmds(ref, base_ref):
        violations.extend(_scan_diff_cmd_outside(repo_root, cmd, allowed))

    untracked = run_git(["ls-files", "--others", "--exclude-standard"], repo_root)
    if untracked.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked.stderr.strip()}")
    for clean in (p.strip().strip('"') for p in untracked.stdout.splitlines()):
        if clean and not clean.startswith(allowed):
            violations.append(
                f"Изменение вне server/, decisions/ и issues/ (?): {clean}"
            )
    return list(dict.fromkeys(violations))


def _collect_added_line_numbers(diff_text: str) -> set[int]:
    """Извлекает номера добавленных строк из вывода `git diff -U0`."""
    added: set[int] = set()
    for line in diff_text.splitlines():
        match = HUNK_ADDED_RE.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count > 0:
            added.update(range(start, start + count))
    return added


def _scan_suppressions_in_source(
    source_text: str,
    rel_path: str,
    allowed_lines: set[int] | None,
) -> list[str]:
    """Ищет директивы подавления среди комментариев Python-кода."""
    violations: list[str] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source_text).readline):
            if tok.type != tokenize.COMMENT:
                continue
            line_no = tok.start[0]
            if allowed_lines is not None and line_no not in allowed_lines:
                continue
            for code, pattern in SUPPRESSION_PATTERNS:
                if pattern.search(tok.string):
                    violations.append(
                        f"Добавлена директива подавления [{code}] в "
                        f"{rel_path}:{line_no}: {tok.string.strip()}"
                    )
    except (tokenize.TokenError, IndentationError):
        pass
    return violations


def _scan_git_diff_suppressions(
    repo_root: Path,
    git_path: str,
    rel_path: str,
    diff_args: list[str],
    source_text: str | None,
) -> list[str]:
    """Проверяет добавленные строки одного `git diff` на директивы подавления."""
    proc = run_git(["diff", "-U0", *diff_args, "--", git_path], repo_root)
    if proc.returncode != 0:
        return []
    added = _collect_added_line_numbers(proc.stdout)
    if not added:
        return []
    if source_text is None:
        show_proc = run_git(["show", f":{git_path}"], repo_root)
        if show_proc.returncode != 0:
            return []
        source_text = show_proc.stdout
    return _scan_suppressions_in_source(source_text, rel_path, added)


def read_candidate_sources(
    repo_root: Path, prefix: str, rel_path: str, status: str, base_ref: str | None
) -> list[str]:
    """Читает содержимое файла из working tree и staged-индекса (если отличается)."""
    sources: list[str] = []
    target = repo_root / f"{prefix}{rel_path}"
    if target.is_file():
        sources.append(target.read_text(encoding="utf-8"))
    if base_ref is None and status != "?":
        staged = run_git(["show", f":{prefix}{rel_path}"], repo_root)
        if staged.returncode == 0 and staged.stdout not in sources:
            sources.append(staged.stdout)
    return sources


def check_diff_suppressions(
    repo_root: Path, prefix: str, rel_path: str, status: str, base_ref: str | None
) -> list[str]:
    """Блокирует директивы подавления в добавленных строках `.py` файлов.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        rel_path: путь к файлу относительно `server/`.
        status: статус изменения файла.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список нарушений.
    """
    if not rel_path.endswith(".py") or status == "D":
        return []
    target = repo_root / f"{prefix}{rel_path}"
    source_text = target.read_text(encoding="utf-8") if target.is_file() else None
    ref = resolve_diff_ref(repo_root, base_ref)
    if status in ("A", "?") or not ref:
        violations: list[str] = []
        for src in read_candidate_sources(
            repo_root, prefix, rel_path, status, base_ref
        ):
            violations.extend(_scan_suppressions_in_source(src, rel_path, None))
        return list(dict.fromkeys(violations))

    git_path = f"{prefix}{rel_path}"
    if base_ref:
        if source_text is None:
            return []
        return _scan_git_diff_suppressions(
            repo_root, git_path, rel_path, [base_ref], source_text
        )

    violations = _scan_git_diff_suppressions(
        repo_root, git_path, rel_path, ["--cached"], None
    )
    if source_text is not None:
        violations.extend(
            _scan_git_diff_suppressions(
                repo_root, git_path, rel_path, [ref], source_text
            )
        )
    return list(dict.fromkeys(violations))


def _collect_aliases(tree: ast.AST, rel_path: str) -> tuple[set[str], set[str]]:
    """Собирает алиасы внутренних модулей и импорты из `unittest.mock`."""
    internal: set[str] = set()
    mocks: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in INTERNAL_PREFIXES:
                    internal.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if (node.level > 0 and rel_path.startswith("src/")) or (
                node.module and node.module.split(".")[0] in INTERNAL_PREFIXES
            ):
                internal.update(a.asname or a.name for a in node.names)
            elif node.module in ("unittest.mock", "mock"):
                mocks.update(
                    a.asname or a.name for a in node.names if a.name in MOCK_CALL_NAMES
                )
    return internal, mocks


def _attr_chain(expr: ast.AST) -> str | None:
    """Извлекает строковое имя из `Constant(str)`, `Name` или цепочки `Attribute`."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        base = _attr_chain(expr.value)
        return f"{base}.{expr.attr}" if base else expr.attr
    return None


def _is_mock_call(func: ast.AST, mock_aliases: set[str]) -> bool:
    """Определяет, является ли вызов моком (`patch`, `monkeypatch.setattr`)."""
    chain = _attr_chain(func)
    if not chain:
        return False
    parts = chain.split(".")
    if len(parts) == 2 and parts[0] == "monkeypatch":
        return parts[1] in MONKEYPATCH_MOCK_ATTRS
    all_mocks = MOCK_CALL_NAMES | mock_aliases
    if parts[-1] in all_mocks and parts[0] != "monkeypatch":
        return True
    return (
        len(parts) >= 2
        and parts[-1] in ("object", "dict", "multiple")
        and parts[-2] in ({"patch"} | mock_aliases)
    )


def _extract_target_arg(node: ast.Call) -> str | None:
    """Извлекает цель мока из первого позиционного или именованного аргумента."""
    if node.args:
        return _attr_chain(node.args[0])
    for kw in node.keywords:
        if kw.arg in ("target", "attribute", "in_dict"):
            return _attr_chain(kw.value)
    return None


def _find_external_marker(lines: list[str], lineno: int) -> str | None:
    """Ищет маркер `# external-api-mock: <причина>` на строке вызова или выше."""
    for idx in (lineno - 1, lineno - 2):
        if 0 <= idx < len(lines):
            match = EXTERNAL_MOCK_MARKER_RE.search(lines[idx])
            if match and match.group(1).strip():
                return match.group(0).strip()
    return None


def check_mock_theater(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    status: str = "?",
    base_ref: str | None = None,
) -> tuple[list[str], list[str]]:
    """Проверяет тестовый файл на запрещённые моки внутренних слоёв.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        rel_path: относительный путь к тестовому файлу.
        status: статус изменения файла.
        base_ref: базовая ссылка или `None`.

    Returns:
        Кортеж `(violations, external_markers)`.
    """
    violations: list[str] = []
    markers: list[str] = []
    for source in read_candidate_sources(repo_root, prefix, rel_path, status, base_ref):
        try:
            tree = ast.parse(source, filename=rel_path)
        except SyntaxError:
            continue
        lines = source.splitlines()
        internal_aliases, mock_aliases = _collect_aliases(tree, rel_path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not _is_mock_call(
                node.func, mock_aliases
            ):
                continue
            target = _extract_target_arg(node)
            root = target.split(".")[0] if target else ""
            if root in INTERNAL_PREFIXES or root in internal_aliases:
                violations.append(
                    f"Запрещённый мок внутреннего модуля ({target}) в "
                    f"{rel_path}:{node.lineno} (маркер # external-api-mock: не обходит)"
                )
                continue
            marker = _find_external_marker(lines, node.lineno)
            if marker:
                markers.append(f"{rel_path}:{node.lineno} — {marker}")
            else:
                violations.append(
                    f"Немаркированный мок в {rel_path}:{node.lineno} "
                    "(добавьте '# external-api-mock: <причина>' для внешнего API)"
                )
    return list(dict.fromkeys(violations)), list(dict.fromkeys(markers))


def check_reject_log_append_only(
    repo_root: Path, prefix: str, status: str, base_ref: str | None
) -> list[str]:
    """Проверяет, что `REJECT_LOG.md` изменяется только добавлением строк.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        status: статус изменения файла.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список нарушений при удалении или правке существующих строк.
    """
    if status in ("A", "?"):
        return []
    if status in ("D", "R"):
        return [f"Удалён или переименован REJECT_LOG.md ({status})"]
    ref = resolve_diff_ref(repo_root, base_ref)
    git_path = f"{prefix}REJECT_LOG.md"
    if not (repo_root / git_path).is_file():
        return ["Удалён REJECT_LOG.md"]
    old_proc = run_git(["show", f"{ref}:{git_path}"], repo_root) if ref else None
    if not old_proc or old_proc.returncode != 0:
        return []
    old_lines = old_proc.stdout.rstrip("\n").splitlines()
    for src_text in read_candidate_sources(
        repo_root, prefix, "REJECT_LOG.md", status, base_ref
    ):
        new_lines = src_text.rstrip("\n").splitlines()
        if len(new_lines) < len(old_lines) or new_lines[: len(old_lines)] != old_lines:
            return ["Изменена или удалена запись в REJECT_LOG.md (в т.ч. staged)"]
    return []
