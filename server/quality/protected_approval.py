"""
Классификация защищённых конфигов, правил и скриптов `quality/` и Human Gate
одобрения их изменений (`server/changes/<slug>/approved_protected.json`).

Одобрение правок защищённых файлов фиксируется **только пользователем** командой
`make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="..."` и
коммитится в Git. `quality/guard.py` проверяет `approved_protected.json` строго
относительно `HEAD` (по единой fail-closed схеме с `approved.sha256` и
`approved_tests.json`), поддерживая правку, удаление, переименование и добавление
новых защищённых файлов (`base_sha256: null` с проверкой отсутствия файла на базе).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from guard_git import get_repo_root_and_prefix, resolve_diff_ref
from spec_guard import validate_change_slug
from test_approval import (
    check_committed_manifests,
    normalize_server_rel_path,
    parse_approval_manifest,
    read_base_file_sha256,
)

APPROVED_PROTECTED_FILENAME = "approved_protected.json"
APPROVED_PROTECTED_REL_PATH_RE = re.compile(
    r"^changes/([^/]+)/approved_protected\.json$"
)

PROTECTED_EXACT: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "Makefile",
        "AGENTS.md",
        "ARCH_INVARIANTS.md",
        ".gitignore",
        "deployment/requirements-dev.txt",
        "tests/helpers.py",
        "app/tests/db_guard.py",
    }
)

PROTECTED_PREFIXES: tuple[str, ...] = (
    ".agents/",
    "quality/",
)


def is_protected_file(rel_path: str) -> bool:
    """Проверяет, относится ли файл к защищённым конфигам, правилам или conftest.

    Тестовые файлы из `quality/tests/` защищаются как категория тестов `quality`
    (через `approved_tests.json`), а не как конфиг, чтобы дописывание новых
    тестов в `quality/tests/` не требовало `approved_protected.json`.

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


def parse_approved_protected_manifest(
    raw_text: str,
) -> dict[str, tuple[str | None, str]]:
    """Строго разбирает и валидирует JSON-манифест `approved_protected.json`.

    Args:
        raw_text: содержимое файла `approved_protected.json`.

    Returns:
        Словарь `{path: (base_sha256_or_none, reason)}`.

    Raises:
        ValueError: при любом нарушении структуры, формата хеша, пустой причине
            или пути вне списка защищённых файлов.
    """
    return parse_approval_manifest(
        raw_text,
        filename=APPROVED_PROTECTED_FILENAME,
        is_allowed_path=is_protected_file,
        path_error_hint=(
            "не относится к защищённым конфигам, правилам или скриптам quality/"
        ),
        allow_null_sha=True,
    )


def approve_protected_changes(
    repo_root: Path,
    prefix: str,
    slug: str,
    raw_paths: list[str],
    reason: str,
    *,
    base_ref: str | None = None,
) -> Path:
    """Записывает или дополняет `changes/<slug>/approved_protected.json`.

    Команду запускает **только пользователь** после согласования причины правки
    защищённых файлов. Для каждого существующего на базе файла фиксируется
    нормализованный по LF SHA-256 на `merge-base main HEAD` (или `HEAD`), а для
    нового защищённого файла — `null` (с последующей проверкой в `guard.py`,
    что на базе файла действительно нет).

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        slug: имя папки задачи в `server/changes/`.
        raw_paths: список путей защищённых файлов.
        reason: непустая причина внесения изменений.
        base_ref: явная git-ссылка или `None` (авто `merge-base main HEAD` / `HEAD`).

    Returns:
        Путь к записанному файлу `approved_protected.json`.
    """
    clean_slug = validate_change_slug(slug)
    clean_reason = reason.strip()
    if not clean_reason:
        raise ValueError("Причина правки (--reason / REASON) не может быть пустой")
    if not raw_paths:
        raise ValueError("Не указан ни один путь к защищённому файлу (--file / FILE)")

    change_dir = repo_root / f"{prefix}changes" / clean_slug
    if not change_dir.is_dir():
        raise ValueError(f"Папка задачи не найдена: {change_dir}")

    ref = resolve_diff_ref(repo_root, base_ref)
    if not ref:
        raise ValueError(
            "Не удалось определить базовый git ref (в репозитории ещё нет HEAD)"
        )

    manifest_path = change_dir / APPROVED_PROTECTED_FILENAME
    entries: dict[str, tuple[str | None, str]] = {}
    if manifest_path.is_file():
        entries = parse_approved_protected_manifest(
            manifest_path.read_text(encoding="utf-8")
        )

    for raw_path in raw_paths:
        rel_path = normalize_server_rel_path(
            raw_path, prefix, label="защищённого файла"
        )
        if not is_protected_file(rel_path):
            raise ValueError(
                f"Файл {rel_path!r} не относится к защищённым конфигам, правилам "
                "или скриптам quality/; одобрение через approved_protected.json "
                "не требуется"
            )
        target_on_disk = repo_root / f"{prefix}{rel_path}"
        if target_on_disk.is_dir():
            raise ValueError(
                f"Путь {rel_path!r} является каталогом; укажите конкретный файл"
            )
        base_sha = read_base_file_sha256(
            repo_root, prefix, rel_path, ref, allow_missing=True
        )
        entries[rel_path] = (base_sha, clean_reason)

    payload = {
        "entries": [
            {"path": path, "base_sha256": sha, "reason": rsn}
            for path, (sha, rsn) in sorted(entries.items())
        ]
    }
    manifest_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest_path


def check_approved_protected(
    repo_root: Path,
    prefix: str,
    base_ref: str | None = None,
) -> tuple[list[str], set[str]]:
    """Проверяет все `changes/*/approved_protected.json` и собирает одобренные пути.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовый git ref или `None`.

    Returns:
        Кортеж `(violations, approved_protected_paths)`.
    """
    return check_committed_manifests(
        repo_root,
        prefix,
        base_ref,
        filename=APPROVED_PROTECTED_FILENAME,
        rel_path_re=APPROVED_PROTECTED_REL_PATH_RE,
        parse_manifest=parse_approved_protected_manifest,
        allow_null_sha=True,
        approve_cmd="make approve-protected",
    )


def main(argv: list[str] | None = None) -> int:
    """CLI-точка входа для `make approve-protected`."""
    parser = argparse.ArgumentParser(
        description=(
            "Одобрение правок защищённых конфигов, правил и скриптов quality/ "
            "(только пользователь)"
        )
    )
    parser.add_argument("--change", required=True, help="Имя папки в server/changes/")
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        help=(
            "Путь к защищённому файлу (относительно server/; можно повторять "
            "или через запятую)"
        ),
    )
    parser.add_argument(
        "--reason",
        required=True,
        help="Обязательная причина внесения изменений в защищённый файл",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Базовый git ref (default: merge-base main HEAD / HEAD)",
    )
    args = parser.parse_args(argv)

    raw_paths: list[str] = []
    for chunk in args.file:
        raw_paths.extend(part.strip() for part in chunk.split(",") if part.strip())

    try:
        repo_root, prefix = get_repo_root_and_prefix()
        manifest_path = approve_protected_changes(
            repo_root,
            prefix,
            args.change,
            raw_paths,
            args.reason,
            base_ref=args.base,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"PROTECTED APPROVAL ERROR: {exc}", file=sys.stderr)
        return 1

    rel_manifest = manifest_path.relative_to(repo_root).as_posix()
    print(f"PROTECTED CHANGE APPROVED: записан {manifest_path}")
    print(
        f"Закоммитьте {rel_manifest} перед запуском make verify:\n"
        f"  git add {rel_manifest}\n"
        f"  git commit -m 'Одобрена правка защищённых файлов ({args.change})'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
