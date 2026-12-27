"""
Защита утверждённых спецификаций (`approved.sha256`) и вычисление
детерминированных отпечатков (`target_fingerprint`) для спеки и рабочего дерева.

Модуль используется из `quality/guard.py` (в составе `make verify`),
`quality/review_gate.py` и напрямую через `make approve-spec CHANGE=<slug>`.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys

from guard_git import (
    SERVER_ROOT,
    get_repo_root_and_prefix,
    resolve_diff_ref,
    run_git,
    to_server_rel,
)

APPROVED_FILENAME = "approved.sha256"
# Канонический порядок файлов спеки в `approved.sha256` и `spec_review` fingerprint.
# Чеклист `tasks.md` намеренно исключён, чтобы править его без переутверждения.
TRACKED_SPEC_FILES: tuple[str, ...] = ("proposal.md", "spec.md", "design.md")
TRACKED_SPEC_SET = frozenset(TRACKED_SPEC_FILES)

APPROVED_LINE_RE = re.compile(r"^([0-9a-f]{64})  ([A-Za-z0-9_.-]+)$")
APPROVED_REL_PATH_RE = re.compile(r"^changes/([^/]+)/approved\.sha256$")
FRONTMATTER_KEY_RE = re.compile(r"^spec_required\s*:(.*)$")


def run_git_bytes(args: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    """Выполняет git-команду и возвращает сырые байты stdout/stderr.

    Используется для чтения diff и содержимого объектов индекса без риска
    повредить бинарные данные или зависеть от системной кодировки.

    Args:
        args: аргументы команды `git`.
        cwd: рабочий каталог.

    Returns:
        Результат `subprocess.run` в бинарном режиме.
    """
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=cwd,
        capture_output=True,
        check=False,
    )


def validate_change_slug(slug: str) -> str:
    """Проверяет имя папки задачи на отсутствие path traversal и пустых значений.

    Args:
        slug: имя каталога внутри `server/changes/`.

    Returns:
        Проверенная строка `slug`.

    Raises:
        ValueError: если `slug` пуст или содержит разделители/управляющие символы.
    """
    if (
        not slug
        or slug.strip() != slug
        or slug in (".", "..")
        or "/" in slug
        or "\\" in slug
        or "\x00" in slug
    ):
        raise ValueError(f"Некорректный идентификатор задачи CHANGE: {slug!r}")
    return slug


def compute_normalized_sha256(raw_bytes: bytes) -> str:
    """Вычисляет SHA-256 UTF-8 текста с нормализацией переводов строк к LF.

    Нормализация `\r\n` и `\r` к `\n` гарантирует стабильный дайджест
    независимо от настроек `core.autocrlf` и ОС разработчика.

    Args:
        raw_bytes: сырое содержимое Markdown-файла.

    Returns:
        Шестнадцатеричная строка SHA-256 в нижнем регистре (64 символа).

    Raises:
        ValueError: если файл не является корректным UTF-8.
    """
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Файл не является корректным UTF-8: {exc}") from exc
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_spec_required(proposal_text: str) -> bool:
    """Извлекает булев флаг `spec_required` из YAML-шапки `proposal.md`.

    Args:
        proposal_text: текст файла `proposal.md`.

    Returns:
        `True`, если в шапке указано `spec_required: true`; `False` при `false`
        или отсутствии флага.

    Raises:
        ValueError: если ключ `spec_required` присутствует, но не равен `true`/`false`.
    """
    lines = proposal_text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            return False
        match = FRONTMATTER_KEY_RE.match(stripped)
        if not match:
            continue
        raw_val = match.group(1).split("#", 1)[0].strip().strip("\"'").lower()
        if raw_val == "true":
            return True
        if raw_val == "false":
            return False
        raise ValueError(
            f"Некорректное значение spec_required в proposal.md: {match.group(1)!r}"
        )
    return False


def _collect_canonical_manifest(change_dir: Path) -> str:
    """Формирует канонический текст `approved.sha256` по файлам в `change_dir`.

    Args:
        change_dir: путь к папке задачи `server/changes/<slug>/`.

    Returns:
        Многострочный текст вида `<sha256>  <filename>\n`.

    Raises:
        ValueError: если нет `proposal.md` или `spec.md` при `spec_required: true`.
    """
    if not change_dir.is_dir():
        raise ValueError(f"Папка задачи не найдена: {change_dir}")
    proposal_path = change_dir / "proposal.md"
    if not proposal_path.is_file():
        raise ValueError(f"Отсутствует обязательный файл proposal.md в {change_dir}")

    proposal_bytes = proposal_path.read_bytes()
    proposal_text = proposal_bytes.decode("utf-8")
    spec_required = parse_spec_required(proposal_text)
    if spec_required and not (change_dir / "spec.md").is_file():
        raise ValueError(
            f"Для задачи с spec_required: true отсутствует spec.md в {change_dir}"
        )

    lines: list[str] = []
    for filename in TRACKED_SPEC_FILES:
        file_path = change_dir / filename
        if not file_path.is_file():
            continue
        digest = compute_normalized_sha256(file_path.read_bytes())
        lines.append(f"{digest}  {filename}")
    return "\n".join(lines) + "\n"


def generate_approved_sha256(change_dir: Path) -> Path:
    """Создаёт или обновляет канонический файл `approved.sha256` в папке задачи.

    Args:
        change_dir: путь к папке задачи `server/changes/<slug>/`.

    Returns:
        Путь к записанному файлу `approved.sha256`.
    """
    manifest = _collect_canonical_manifest(change_dir)
    approved_path = change_dir / APPROVED_FILENAME
    approved_path.write_text(manifest, encoding="utf-8", newline="\n")
    return approved_path


def parse_approved_manifest(raw_text: str) -> dict[str, str]:
    """Разбирает и строго валидирует содержимое `approved.sha256`.

    Отклоняет пустой файл, пустые/неформатные строки, дубликаты и любые файлы
    вне белого списка `TRACKED_SPEC_FILES` (в том числе `tasks.md` и path traversal).

    Args:
        raw_text: текстовое содержимое `approved.sha256`.

    Returns:
        Словарь `{filename: sha256_hex}`.

    Raises:
        ValueError: при любом нарушении формата.
    """
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.splitlines()
    if not raw_lines:
        raise ValueError("Файл approved.sha256 пуст")

    entries: dict[str, str] = {}
    for idx, line in enumerate(raw_lines, start=1):
        match = APPROVED_LINE_RE.match(line)
        if not match:
            raise ValueError(
                f"Некорректный формат строки {idx} в approved.sha256: {line!r}"
            )
        digest, filename = match.groups()
        if filename not in TRACKED_SPEC_SET:
            raise ValueError(
                f"Недопустимый файл {filename!r} в approved.sha256 (строка {idx})"
            )
        if filename in entries:
            raise ValueError(f"Дублирующая запись {filename!r} в approved.sha256")
        entries[filename] = digest

    if "proposal.md" not in entries:
        raise ValueError(
            "В approved.sha256 отсутствует обязательная запись proposal.md"
        )
    return entries


def _verify_staged_spec_file(
    repo_root: Path,
    git_path: str,
    rel_label: str,
    expected_digest: str,
) -> str | None:
    """Проверяет staged-изменение файла спеки против `expected_digest`.

    Проверяет индекс только если файл действительно имеет staged-отличие от `HEAD`
    (или `HEAD` ещё не создан), чтобы ловить staged-only подмену/удаление при
    чистом working tree и не конфликтовать с рабочим пересчётом `approved.sha256`.
    """
    head_exists = run_git(["rev-parse", "--verify", "HEAD"], repo_root).returncode == 0
    if head_exists:
        staged_diff = run_git(
            ["diff", "--name-status", "--cached", "HEAD", "--", git_path], repo_root
        )
        if staged_diff.returncode != 0:
            err = staged_diff.stderr.strip()
            raise RuntimeError(f"git diff --cached failed for {rel_label}: {err}")
        if not staged_diff.stdout.strip():
            return None

    staged = run_git_bytes(["show", f":{git_path}"], repo_root)
    if staged.returncode == 0:
        try:
            actual = compute_normalized_sha256(staged.stdout)
        except ValueError as exc:
            return f"Некорректный staged-файл {rel_label}: {exc}"
        if actual != expected_digest:
            return (
                f"Файл {rel_label} изменён в git-индексе (staged) "
                f"относительно approved.sha256"
            )
        return None

    if head_exists:
        return f"Файл {rel_label} удалён из git-индекса относительно approved.sha256"
    return None


def _verify_staged_approved_manifest(
    repo_root: Path,
    git_path: str,
    rel_approved: str,
) -> str | None:
    """Проверяет формат staged-версии `approved.sha256`, если файл изменён в индексе."""
    head_exists = run_git(["rev-parse", "--verify", "HEAD"], repo_root).returncode == 0
    diff_cmd = (
        ["diff", "--name-status", "--cached", "HEAD", "--", git_path]
        if head_exists
        else ["diff", "--name-status", "--cached", "--", git_path]
    )
    staged_diff = run_git(diff_cmd, repo_root)
    if staged_diff.returncode != 0:
        err = staged_diff.stderr.strip()
        raise RuntimeError(f"git diff --cached failed for {rel_approved}: {err}")
    if not staged_diff.stdout.strip():
        return None
    staged_manifest = run_git_bytes(["show", f":{git_path}"], repo_root)
    if staged_manifest.returncode != 0:
        return None
    try:
        parse_approved_manifest(staged_manifest.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return f"Битый staged-файл {rel_approved} в git-индексе: {exc}"
    return None


def verify_approved_dir(
    change_dir: Path,
    repo_root: Path | None = None,
    prefix: str = "",
) -> list[str]:
    """Проверяет целостность `approved.sha256` и всех перечисленных в нём файлов.

    Проверяет как файлы в working tree, так и staged-версии в git-индексе
    (если передан `repo_root`), чтобы staged-only правка спеки не обходила гард.

    Args:
        change_dir: путь к папке задачи `server/changes/<slug>/`.
        repo_root: корень git-репозитория (или `None` вне git).
        prefix: префикс `server/` в репозитории.

    Returns:
        Список строковых описаний нарушений (пустой при валидной спеке).
    """
    slug = change_dir.name
    approved_path = change_dir / APPROVED_FILENAME
    rel_approved = f"changes/{slug}/{APPROVED_FILENAME}"
    if not approved_path.is_file():
        return [f"Отсутствует файл {rel_approved}"]

    try:
        raw_text = approved_path.read_text(encoding="utf-8")
        entries = parse_approved_manifest(raw_text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return [f"Битый {rel_approved}: {exc}"]

    violations: list[str] = []
    if repo_root is not None:
        staged_manifest_err = _verify_staged_approved_manifest(
            repo_root, f"{prefix}{rel_approved}", rel_approved
        )
        if staged_manifest_err:
            violations.append(staged_manifest_err)
    for filename, expected_digest in entries.items():
        rel_file = f"changes/{slug}/{filename}"
        file_path = change_dir / filename
        if not file_path.is_file():
            violations.append(
                f"Отсутствует файл {rel_file}, перечисленный в {rel_approved}"
            )
        else:
            try:
                actual_digest = compute_normalized_sha256(file_path.read_bytes())
            except (OSError, ValueError) as exc:
                violations.append(f"Не удалось прочитать {rel_file}: {exc}")
            else:
                if actual_digest != expected_digest:
                    violations.append(
                        f"Файл {rel_file} изменён после утверждения ({rel_approved})"
                    )
        if repo_root is not None:
            git_path = f"{prefix}{rel_file}"
            staged_err = _verify_staged_spec_file(
                repo_root, git_path, rel_file, expected_digest
            )
            if staged_err:
                violations.append(staged_err)

    proposal_path = change_dir / "proposal.md"
    if proposal_path.is_file():
        try:
            if (
                parse_spec_required(proposal_path.read_text(encoding="utf-8"))
                and "spec.md" not in entries
            ):
                violations.append(
                    f"В {rel_approved} отсутствует spec.md при spec_required: true"
                )
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            violations.append(f"Ошибка разбора шапки changes/{slug}/proposal.md: {exc}")

    return list(dict.fromkeys(violations))


def _parse_approved_name_status(output: str, prefix: str) -> list[tuple[str, str]]:
    """Извлекает пары `(status, rel_path)` для `approved.sha256` из `git diff`."""
    entries: list[tuple[str, str]] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        for raw_path in parts[1:]:
            rel = to_server_rel(raw_path, prefix)
            if rel and APPROVED_REL_PATH_RE.match(rel):
                entries.append((status, rel))
    return entries


def is_full_change_dir_removal(
    repo_root: Path,
    prefix: str,
    slug: str,
    staged_deleted: bool,
) -> bool:
    """Возвращает `True`, только если папка `changes/<slug>/` удалена целиком.

    При обычном `rm -rf` working tree не содержит файлов папки; при `git rm -rf`
    файлы отсутствуют и в working tree, и в git-индексе. Одиночное удаление
    `approved.sha256` / `approved_tests.json` или staged-удаление при оставшихся
    файлах на диске возвращает `False`.
    """
    change_dir = repo_root / f"{prefix}changes/{slug}"
    if change_dir.exists() and any(p.is_file() for p in change_dir.rglob("*")):
        return False
    if staged_deleted:
        tracked = run_git(
            ["ls-files", "--", f"{prefix}changes/{slug}"],
            repo_root,
        )
        if tracked.returncode != 0:
            raise RuntimeError(f"git ls-files failed: {tracked.stderr.strip()}")
        if tracked.stdout.strip():
            return False
    else:
        staged_changes = run_git(
            [
                "diff",
                "--name-status",
                "--cached",
                "HEAD",
                "--",
                f"{prefix}changes/{slug}",
            ],
            repo_root,
        )
        if staged_changes.returncode != 0:
            err = staged_changes.stderr.strip()
            raise RuntimeError(f"git diff --cached failed for changes/{slug}: {err}")
        if staged_changes.stdout.strip():
            return False
    return True


_is_full_change_dir_removal = is_full_change_dir_removal


def _check_approved_head_protection(
    repo_root: Path,
    prefix: str,
    allowed_protected: set[str],
) -> list[str]:
    """Блокирует незакоммиченные правки `changes/*/approved.sha256` от `HEAD`.

    Проверка намеренно ведётся от `HEAD`, а не от `merge-base main HEAD`, чтобы
    закоммиченный пользователем на ветке `change-NNNN-slug` файл `approved.sha256`
    проходил без `ALLOW_PROTECTED_PATHS`.
    """
    changes_scope = f"{prefix}changes"
    head_exists = run_git(["rev-parse", "--verify", "HEAD"], repo_root).returncode == 0

    staged_cmd = (
        ["diff", "--name-status", "--cached", "HEAD", "--", changes_scope]
        if head_exists
        else ["diff", "--name-status", "--cached", "--", changes_scope]
    )
    staged_proc = run_git(staged_cmd, repo_root)
    if staged_proc.returncode != 0:
        raise RuntimeError(f"git diff --cached failed: {staged_proc.stderr.strip()}")
    staged_entries = _parse_approved_name_status(staged_proc.stdout, prefix)

    wt_entries: list[tuple[str, str]] = []
    if head_exists:
        wt_proc = run_git(
            ["diff", "--name-status", "HEAD", "--", changes_scope], repo_root
        )
        if wt_proc.returncode != 0:
            raise RuntimeError(f"git diff HEAD failed: {wt_proc.stderr.strip()}")
        wt_entries = _parse_approved_name_status(wt_proc.stdout, prefix)

    untracked_proc = run_git(
        ["ls-files", "--others", "--exclude-standard", "--", changes_scope],
        repo_root,
    )
    if untracked_proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked_proc.stderr.strip()}")
    untracked_entries: list[tuple[str, str]] = []
    for raw_path in untracked_proc.stdout.splitlines():
        rel = to_server_rel(raw_path, prefix)
        if rel and APPROVED_REL_PATH_RE.match(rel):
            untracked_entries.append(("?", rel))

    staged_deleted_paths = {rel for status, rel in staged_entries if status == "D"}
    all_entries = list(
        dict.fromkeys([*staged_entries, *wt_entries, *untracked_entries])
    )

    violations: list[str] = []
    for status, rel_path in all_entries:
        if rel_path in allowed_protected:
            continue
        match = APPROVED_REL_PATH_RE.match(rel_path)
        if not match:
            continue
        slug = match.group(1)
        if status == "D" and _is_full_change_dir_removal(
            repo_root,
            prefix,
            slug,
            staged_deleted=rel_path in staged_deleted_paths,
        ):
            continue
        violations.append(
            f"Незакоммиченное изменение защищённого approved.sha256 относительно HEAD "
            f"({status}): {rel_path}"
        )
    return violations


def check_approved_specs(
    repo_root: Path,
    prefix: str,
    allowed_protected: set[str] | None = None,
) -> list[str]:
    """Выполняет полную проверку всех `server/changes/*/approved.sha256`.

    Сочетает защиту самого `approved.sha256` относительно `HEAD` и верификацию
    SHA-256 всех перечисленных в нём файлов (в working tree и git-индексе).

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        allowed_protected: белый список путей из `ALLOW_PROTECTED_PATHS`.

    Returns:
        Список строковых описаний нарушений.
    """
    protected_allow = allowed_protected or set()
    violations = _check_approved_head_protection(repo_root, prefix, protected_allow)

    changes_dir = repo_root / f"{prefix}changes"
    if changes_dir.is_dir():
        for approved_file in sorted(changes_dir.glob(f"*/{APPROVED_FILENAME}")):
            if approved_file.is_file():
                violations.extend(
                    verify_approved_dir(
                        approved_file.parent,
                        repo_root=repo_root,
                        prefix=prefix,
                    )
                )
    return list(dict.fromkeys(violations))


def compute_spec_fingerprint(change_dir: Path) -> str:
    """Вычисляет детерминированный SHA-256 отпечаток спеки задачи (`spec_review`).

    Хеширует канонический манифест по `proposal.md`, `spec.md` и (если есть)
    `design.md`, не завися от переводов строк и правок в `tasks.md`.

    Args:
        change_dir: путь к папке задачи `server/changes/<slug>/`.

    Returns:
        Шестнадцатеричная строка SHA-256 (64 символа).
    """
    manifest = _collect_canonical_manifest(change_dir)
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def compute_diff_fingerprint(
    repo_root: Path,
    prefix: str,
    base_ref: str | None = None,
) -> str:
    """Вычисляет SHA-256 отпечаток текущего состояния diff + untracked (`diff_review`).

    Включает базовый коммит, staged-diff (`--cached`), working-tree diff и
    содержимое всех неотслеживаемых файлов в рабочей области (`server/` и `decisions/`).

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: явная git-ссылка или `None` (авто: `merge-base main HEAD` / `HEAD`).

    Returns:
        Шестнадцатеричная строка SHA-256 (64 символа).

    Raises:
        RuntimeError: при сбое любой git-команды (fail-closed).
    """
    scopes = [prefix.rstrip("/"), "decisions"] if prefix else ["."]
    ref = resolve_diff_ref(repo_root, base_ref)
    hasher = hashlib.sha256()

    if ref:
        rev_proc = run_git(["rev-parse", ref], repo_root)
        if rev_proc.returncode != 0:
            raise RuntimeError(f"git rev-parse {ref} failed: {rev_proc.stderr.strip()}")
        hasher.update(f"BASE:{rev_proc.stdout.strip()}\n".encode())
        diff_cmds = [
            ("CACHED", ["diff", "--binary", "--cached", ref, "--", *scopes]),
            ("WORKTREE", ["diff", "--binary", ref, "--", *scopes]),
        ]
    else:
        hasher.update(b"BASE:EMPTY\n")
        diff_cmds = [
            ("CACHED", ["diff", "--binary", "--cached", "--", *scopes]),
            ("WORKTREE", ["diff", "--binary", "--", *scopes]),
        ]

    for label, cmd in diff_cmds:
        proc = run_git_bytes(cmd, repo_root)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"git {cmd[0]} failed: {err}")
        hasher.update(f"SECTION:{label}:{len(proc.stdout)}\n".encode())
        hasher.update(proc.stdout)
        hasher.update(b"\n")

    untracked_proc = run_git(
        ["ls-files", "--others", "--exclude-standard", "--", *scopes],
        repo_root,
    )
    if untracked_proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked_proc.stderr.strip()}")

    untracked_paths = sorted(
        line for line in untracked_proc.stdout.splitlines() if line
    )
    for rel_git_path in untracked_paths:
        target = repo_root / rel_git_path
        path_bytes = rel_git_path.encode("utf-8")
        if target.is_symlink():
            payload = f"SYMLINK:{target.readlink()}".encode()
        elif target.is_file():
            payload = target.read_bytes()
        else:
            payload = b""
        hasher.update(f"UNTRACKED:{len(path_bytes)}:".encode())
        hasher.update(path_bytes)
        hasher.update(f":{len(payload)}\n".encode())
        hasher.update(payload)
        hasher.update(b"\n")

    return hasher.hexdigest()


def _resolve_change_dir(slug: str, server_root: Path) -> Path:
    """Возвращает проверенный путь `server_root/changes/<slug>`."""
    clean_slug = validate_change_slug(slug)
    return server_root / "changes" / clean_slug


def main(argv: list[str] | None = None) -> int:
    """CLI-точка входа для `approve`, `verify` и `fingerprint`.

    Args:
        argv: список аргументов командной строки (или `None` для `sys.argv[1:]`).

    Returns:
        Код завершения процесса: 0 при успехе, 1 при ошибке.
    """
    parser = argparse.ArgumentParser(
        description="Управление approved.sha256 и отпечатками спеки/diff"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    approve_p = sub.add_parser(
        "approve", help="Сгенерировать approved.sha256 (только пользователь)"
    )
    approve_p.add_argument("--change", required=True, help="Имя папки в changes/")
    approve_p.add_argument(
        "--server-root",
        default=str(SERVER_ROOT),
        help="Корень каталога server/ (для изолированных проверок)",
    )

    verify_p = sub.add_parser("verify", help="Проверить approved.sha256 задачи")
    verify_p.add_argument("--change", required=True, help="Имя папки в changes/")
    verify_p.add_argument(
        "--server-root",
        default=str(SERVER_ROOT),
        help="Корень каталога server/ (для изолированных проверок)",
    )

    fp_p = sub.add_parser(
        "fingerprint", help="Вывести SHA-256 target_fingerprint для ревью"
    )
    fp_p.add_argument(
        "--mode",
        required=True,
        choices=("spec_review", "diff_review"),
        help="Режим вычисления отпечатка",
    )
    fp_p.add_argument("--change", default=None, help="Имя папки в changes/")
    fp_p.add_argument("--base", default=None, help="Базовый git ref для diff_review")
    fp_p.add_argument(
        "--server-root",
        default=str(SERVER_ROOT),
        help="Корень каталога server/ (для spec_review)",
    )

    args = parser.parse_args(argv)

    try:
        if args.command == "approve":
            change_dir = _resolve_change_dir(args.change, Path(args.server_root))
            approved_path = generate_approved_sha256(change_dir)
            rel_hint = f"server/changes/{change_dir.name}/{APPROVED_FILENAME}"
            print(f"SPEC APPROVED: записан {approved_path}")
            print(
                f"Закоммитьте {rel_hint} перед запуском реализации "
                f"(git add {rel_hint} && "
                f"git commit -m 'Approve spec {change_dir.name}')."
            )
            return 0

        if args.command == "verify":
            change_dir = _resolve_change_dir(args.change, Path(args.server_root))
            violations = verify_approved_dir(change_dir)
            if violations:
                for item in violations:
                    print(f"SPEC GUARD FAILED: {item}", file=sys.stderr)
                return 1
            print(f"SPEC GUARD PASSED: {change_dir.name}/{APPROVED_FILENAME}")
            return 0

        if args.mode == "spec_review":
            if not args.change:
                raise ValueError("Для режима spec_review требуется --change <slug>")
            change_dir = _resolve_change_dir(args.change, Path(args.server_root))
            print(compute_spec_fingerprint(change_dir))
            return 0

        repo_root, prefix = get_repo_root_and_prefix()
        print(compute_diff_fingerprint(repo_root, prefix, args.base))
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"SPEC GUARD ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
