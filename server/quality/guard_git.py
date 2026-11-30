"""
Git-хелперы и разбор белых списков для guard.py и guard_checks.py.
Определяют базу diff (от merge-base main HEAD на ветках) и читают версии файлов.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

SERVER_ROOT = Path(__file__).resolve().parent.parent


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
    """Возвращает git ref для сравнения: `merge-base main HEAD` на ветках или `HEAD`.

    Args:
        repo_root: корень git-репозитория.
        base_ref: явно заданный ref или `None`.

    Returns:
        Строка ref для `git diff` или `None`, если HEAD ещё не создан.
    """
    if base_ref:
        return base_ref
    head_check = run_git(["rev-parse", "--verify", "HEAD"], repo_root)
    if head_check.returncode != 0:
        return None
    branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root)
    if branch.returncode == 0 and branch.stdout.strip() not in ("", "main"):
        main_check = run_git(["rev-parse", "--verify", "main"], repo_root)
        if main_check.returncode == 0:
            mb = run_git(["merge-base", "main", "HEAD"], repo_root)
            if mb.returncode == 0 and mb.stdout.strip():
                return mb.stdout.strip()
    return "HEAD"


def collect_diff_cmds(
    ref: str | None,
    base_ref: str | None,
    target_scope: str | None = None,
) -> list[list[str]]:
    """Формирует команды `git diff --name-status` для индекса, ветки и working tree.

    Args:
        ref: разрешённый базовый ref (или `None`, если HEAD ещё нет).
        base_ref: явно заданный пользователем ref (или `None`).
        target_scope: ограничивающий путь (например, `server`) или `None`.

    Returns:
        Список команд-аргументов для `run_git`.
    """
    suffix = ["--", target_scope] if target_scope else []
    if base_ref:
        return [["diff", "--name-status", base_ref, *suffix]]
    if ref:
        # Проверяем и staged-индекс относительно базы (включая все коммиты ветки),
        # и working tree относительно базы, чтобы не пропустить staged-only правки.
        return [
            ["diff", "--name-status", "--cached", ref, *suffix],
            ["diff", "--name-status", ref, *suffix],
        ]
    return [["diff", "--name-status", "--cached", *suffix]]


def read_candidate_sources(
    repo_root: Path, prefix: str, rel_path: str, status: str, base_ref: str | None
) -> list[str]:
    """Читает содержимое файла из working tree и staged-индекса (если отличается).

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` (или пустая строка).
        rel_path: путь файла относительно `server/`.
        status: статус изменения файла.
        base_ref: явно заданный ref или `None`.

    Returns:
        Список уникальных текстов файла для проверки.
    """
    sources: list[str] = []
    target = repo_root / f"{prefix}{rel_path}"
    if target.is_file():
        sources.append(target.read_text(encoding="utf-8"))
    if base_ref is None and status != "?":
        staged = run_git(["show", f":{prefix}{rel_path}"], repo_root)
        if staged.returncode == 0 and staged.stdout not in sources:
            sources.append(staged.stdout)
    return sources


def parse_allowed_paths(raw_env: str, cli_paths: list[str], prefix: str) -> set[str]:
    """Разбирает белый список путей из env (через запятую) и CLI-флагов.

    Args:
        raw_env: значение переменной окружения с путями через запятую.
        cli_paths: список путей, переданных через повторяемые CLI-флаги.
        prefix: префикс `server/` (или пустая строка).

    Returns:
        Множество нормализованных путей относительно `server/`.
    """
    raw_items = [item.strip() for item in raw_env.split(",") if item.strip()]
    raw_items.extend(item.strip() for item in cli_paths if item.strip())
    normalized: set[str] = set()
    for item in raw_items:
        clean = item.removeprefix("./")
        if prefix and clean.startswith(prefix):
            clean = clean[len(prefix) :]
        elif not prefix and clean.startswith("server/"):
            clean = clean[len("server/") :]
        if clean:
            normalized.add(clean)
    return normalized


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


def _parse_name_status(output: str, prefix: str) -> list[tuple[str, str]]:
    """Разбирает вывод `git diff --name-status` в список `(status, server_rel_path)`."""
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
    """Собирает список `(status, server_rel_path)` для индекса, ветки и working tree.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовая ветка/коммит для сравнения (или `None`).

    Returns:
        Список пар `(статус_изменения, путь_внутри_server)`.
    """
    target_scope = prefix.rstrip("/") or "."
    ref = resolve_diff_ref(repo_root, base_ref)
    diff_cmds = collect_diff_cmds(ref, base_ref, target_scope)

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


def _compare_baseline_section(
    section: str,
    old_sec: object,
    new_sec: object,
) -> list[str]:
    """Сравнивает одну секцию `{file: {code: count}}` в baseline."""
    if not isinstance(old_sec, dict) or not isinstance(new_sec, dict):
        return []
    violations: list[str] = []
    for fp, codes in new_sec.items():
        old_codes = old_sec.get(fp, {})
        if not isinstance(codes, dict) or not isinstance(old_codes, dict):
            continue
        for code, cnt in codes.items():
            prev_cnt = old_codes.get(code, 0)
            if isinstance(cnt, int) and isinstance(prev_cnt, int) and cnt > prev_cnt:
                violations.append(
                    "Нарушен zero-growth quality_baseline.json: "
                    f"{section}[{fp}][{code}] {prev_cnt} -> {cnt}"
                )
    return violations


def _compare_baseline_dicts(
    old_data: dict[str, object],
    new_data: dict[str, object],
) -> list[str]:
    """Сравнивает старый и новый baseline на отсутствие роста нарушений."""
    violations: list[str] = []
    old_max = old_data.get("max_file_lines", 0)
    new_max = new_data.get("max_file_lines", 0)
    if isinstance(old_max, int) and isinstance(new_max, int) and new_max > old_max:
        violations.append(
            "Нарушен zero-growth quality_baseline.json: "
            f"max_file_lines {old_max} -> {new_max}"
        )

    old_sizes = old_data.get("file_sizes", {})
    new_sizes = new_data.get("file_sizes", {})
    if isinstance(old_sizes, dict) and isinstance(new_sizes, dict):
        for fp, val in new_sizes.items():
            prev = old_sizes.get(fp, 0)
            if isinstance(val, int) and isinstance(prev, int) and val > prev:
                violations.append(
                    "Нарушен zero-growth quality_baseline.json: "
                    f"file_sizes[{fp}] {prev} -> {val}"
                )

    for section in ("ruff", "mypy", "vulture", "suppressions"):
        violations.extend(
            _compare_baseline_section(
                section, old_data.get(section), new_data.get(section)
            )
        )
    return violations


def check_baseline_zero_growth(
    repo_root: Path,
    prefix: str,
    status: str,
    base_ref: str | None,
) -> list[str]:
    """Проверяет, что `quality/quality_baseline.json` не вырос ни по одной метрике.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/`.
        status: статус изменения файла.
        base_ref: базовая ссылка или `None`.

    Returns:
        Список нарушений zero-growth.
    """
    if status in ("A", "?", "D", "R"):
        return []
    ref = resolve_diff_ref(repo_root, base_ref)
    if not ref:
        return []
    git_path = f"{prefix}quality/quality_baseline.json"
    old_proc = run_git(["show", f"{ref}:{git_path}"], repo_root)
    if old_proc.returncode != 0:
        return []
    try:
        old_data = json.loads(old_proc.stdout)
    except json.JSONDecodeError:
        return []
    if not isinstance(old_data, dict):
        return []

    violations: list[str] = []
    for src_text in read_candidate_sources(
        repo_root, prefix, "quality/quality_baseline.json", status, base_ref
    ):
        try:
            new_data = json.loads(src_text)
        except json.JSONDecodeError:
            violations.append("Невалидный JSON в quality/quality_baseline.json")
            continue
        if isinstance(new_data, dict):
            violations.extend(_compare_baseline_dicts(old_data, new_data))
    return list(dict.fromkeys(violations))
