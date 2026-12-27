"""
Git-хелперы и разбор белых списков для guard.py и guard_checks.py.
Определяют базу diff (от merge-base main HEAD на ветках) и читают версии файлов.
"""

from __future__ import annotations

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
    # Отключаем восьмеричное экранирование не-ASCII путей (core.quotepath=false)
    # и фиксируем UTF-8, чтобы кириллические и иные не-ASCII имена файлов не
    # ломали разбор вывода git и не зависели от локали окружения.
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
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
    target_scope: str | None = None,
) -> list[list[str]]:
    """Формирует команды `git diff --name-status` для индекса, ветки и working tree.

    Args:
        ref: разрешённый базовый ref (включая явно переданный `--base`) или `None`,
            если `HEAD` ещё не создан.
        target_scope: ограничивающий путь (например, `server`) или `None`.

    Returns:
        Список команд-аргументов для `run_git`.
    """
    suffix = ["--", target_scope] if target_scope else []
    if ref:
        # Проверяем и staged-индекс относительно базы (включая все коммиты ветки
        # и режим --base <ref>), и working tree относительно той же базы, чтобы
        # не пропустить staged-only правки при чистом working tree.
        return [
            ["diff", "--name-status", "--cached", ref, *suffix],
            ["diff", "--name-status", ref, *suffix],
        ]
    return [["diff", "--name-status", "--cached", *suffix]]


def read_candidate_sources(
    repo_root: Path, prefix: str, rel_path: str, status: str
) -> list[str]:
    """Читает содержимое файла из working tree и staged-индекса (если отличается).

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` (или пустая строка).
        rel_path: путь файла относительно `server/`.
        status: статус изменения файла.

    Returns:
        Список уникальных текстов файла для проверки.
    """
    sources: list[str] = []
    target = repo_root / f"{prefix}{rel_path}"
    if target.is_file():
        sources.append(target.read_text(encoding="utf-8"))
    if status != "?":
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
    diff_cmds = collect_diff_cmds(ref, target_scope)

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


def collect_rename_destinations(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
) -> dict[str, str]:
    """Собирает карту `{new_rel_path: old_rel_path}` для переименований (`R`) в diff.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовая ветка/коммит или `None`.

    Returns:
        Словарь соответствия нового пути исходному пути внутри `server/`.
    """
    target_scope = prefix.rstrip("/") or "."
    ref = resolve_diff_ref(repo_root, base_ref)
    diff_cmds = collect_diff_cmds(ref, target_scope)

    renames: dict[str, str] = {}
    for cmd in diff_cmds:
        proc = run_git(cmd, repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git diff failed: {proc.stderr.strip()}")
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 3 or not parts[0].startswith("R"):
                continue
            old_rel = to_server_rel(parts[1], prefix)
            new_rel = to_server_rel(parts[2], prefix)
            if old_rel and new_rel:
                renames[new_rel] = old_rel
    return renames
