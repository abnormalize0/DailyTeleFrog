"""
Классификация тестов по 5 категориям и Human Gate одобрения правок защищённых
тестов (`server/changes/<slug>/approved_tests.json`).

Категории тестов:
- `spec` (`tests/spec/**`) — требования из `server/specs/` и `decisions/`
  (защищена);
- `security` (`tests/security/**`) — атомарность, конкурентность, безопасность
  (защищена);
- `infra` (`tests/infra/**`) — производительность (`perf/`) и инфраструктура
  (`ops/`) (защищена);
- `quality` (`tests/quality/**`, `quality/tests/**`) — проверки качества кода
  (защищена);
- `internal` (`src/**/tests/**`) — внутренние unit-тесты (свободно редактируема).

Одобрение правок защищённых групп 1–4 фиксируется **только пользователем**
командой `make approve-test-change CHANGE=<slug> FILE=<path> REASON="..."` и
коммитится в Git. `quality/guard.py` проверяет `approved_tests.json` строго
относительно `HEAD` (как `approved.sha256` в `quality/spec_guard.py`), чтобы
агент не мог самостоятельно создать или подменить одобрение.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from guard_git import (
    get_repo_root_and_prefix,
    resolve_diff_ref,
    run_git,
    to_server_rel,
)
from spec_guard import (
    compute_normalized_sha256,
    is_full_change_dir_removal,
    run_git_bytes,
    validate_change_slug,
)

APPROVED_TESTS_FILENAME = "approved_tests.json"
APPROVED_TESTS_REL_PATH_RE = re.compile(r"^changes/([^/]+)/approved_tests\.json$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
INTERNAL_TEST_FILE_RE = re.compile(r"^src/(?:.+/)?tests(?:/[^/]+)+\.py$")
QUALITY_TEST_FILE_RE = re.compile(r"^quality/tests(?:/[^/]+)+\.py$")
TESTS_FILE_RE = re.compile(r"^tests(?:/[^/]+)+\.py$")

PROTECTED_TEST_CATEGORIES: frozenset[str] = frozenset(
    {"spec", "security", "infra", "quality"}
)
ALLOWED_ENTRY_KEYS: frozenset[str] = frozenset({"path", "base_sha256", "reason"})


def classify_test_category(rel_path: str) -> str | None:
    """Определяет категорию тестового файла по его пути относительно `server/`.

    `conftest.py` и `tests/helpers.py` относятся к защищённым инфраструктурным
    файлам (`is_protected_file`) и возвращают `None`. Любой прочий `.py`-файл
    внутри `tests/` вне явных подкаталогов по умолчанию считается защищённым
    (`spec`, fail-closed).

    Args:
        rel_path: относительный POSIX-путь от корня `server/`.

    Returns:
        Имя категории (`"spec"`, `"security"`, `"infra"`, `"quality"`, `"internal"`)
        либо `None`, если файл не является тестовым модулем.
    """
    if (
        rel_path == "conftest.py"
        or rel_path.endswith("/conftest.py")
        or rel_path == "tests/helpers.py"
    ):
        return None
    if QUALITY_TEST_FILE_RE.match(rel_path):
        return "quality"
    if INTERNAL_TEST_FILE_RE.match(rel_path):
        return "internal"
    if not TESTS_FILE_RE.match(rel_path):
        return None
    if rel_path.startswith("tests/spec/"):
        return "spec"
    if rel_path.startswith("tests/security/"):
        return "security"
    if rel_path.startswith("tests/infra/"):
        return "infra"
    if rel_path.startswith("tests/quality/"):
        return "quality"
    # Fail-closed: файлы в корне `tests/` или старых путях вроде `tests/routes/`
    # считаются защищёнными (`spec`), чтобы их нельзя было править в обход гарда.
    return "spec"


def is_protected_test_file(rel_path: str) -> bool:
    """Возвращает `True`, если файл относится к защищённым категориям 1–4."""
    category = classify_test_category(rel_path)
    return category in PROTECTED_TEST_CATEGORIES


def _normalize_server_test_path(raw_path: str, prefix: str) -> str:
    """Нормализует путь тестового файла от `server/` и проверяет безопасность."""
    clean = raw_path.strip().replace("\\", "/").removeprefix("./")
    if prefix and clean.startswith(prefix):
        clean = clean[len(prefix) :]
    elif not prefix and clean.startswith("server/"):
        clean = clean[len("server/") :]
    if (
        not clean
        or clean.startswith("/")
        or "\x00" in clean
        or ".." in clean.split("/")
    ):
        raise ValueError(f"Некорректный путь тестового файла: {raw_path!r}")
    return clean


def parse_approved_tests_manifest(raw_text: str) -> dict[str, tuple[str, str]]:
    """Строго разбирает и валидирует JSON-манифест `approved_tests.json`.

    Args:
        raw_text: содержимое файла `approved_tests.json`.

    Returns:
        Словарь `{path: (base_sha256, reason)}`.

    Raises:
        ValueError: при любом нарушении структуры, формата хеша, пустой причине
            или недопустимом пути.
    """
    try:
        parsed: object = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Некорректный JSON в {APPROVED_TESTS_FILENAME}: {exc}"
        ) from exc

    if not isinstance(parsed, dict) or set(parsed.keys()) != {"entries"}:
        raise ValueError(
            f"{APPROVED_TESTS_FILENAME} должен быть JSON-объектом с единственным "
            "ключом 'entries'"
        )
    raw_entries = parsed["entries"]
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValueError(
            f"Поле 'entries' в {APPROVED_TESTS_FILENAME} должно быть непустым списком"
        )

    result: dict[str, tuple[str, str]] = {}
    for idx, item in enumerate(raw_entries):
        ctx = f"entries[{idx}]"
        if not isinstance(item, dict) or set(item.keys()) != ALLOWED_ENTRY_KEYS:
            raise ValueError(
                f"Элемент {ctx} должен содержать ровно ключи "
                f"{sorted(ALLOWED_ENTRY_KEYS)}"
            )
        raw_path = item["path"]
        raw_sha = item["base_sha256"]
        raw_reason = item["reason"]
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"В {ctx} поле 'path' должно быть непустой строкой")
        if (
            raw_path != raw_path.strip()
            or raw_path.startswith("/")
            or "\\" in raw_path
            or "\x00" in raw_path
            or ".." in raw_path.split("/")
        ):
            raise ValueError(f"В {ctx} некорректный путь 'path': {raw_path!r}")
        if not is_protected_test_file(raw_path):
            raise ValueError(
                f"В {ctx} путь {raw_path!r} не относится к защищённым "
                "группам тестов 1–4"
            )
        if not isinstance(raw_sha, str) or not SHA256_HEX_RE.match(raw_sha):
            raise ValueError(
                f"В {ctx} поле 'base_sha256' должно быть 64-символьным SHA-256 hex"
            )
        if not isinstance(raw_reason, str) or not raw_reason.strip():
            raise ValueError(
                f"В {ctx} поле 'reason' обязательно и не может быть пустым"
            )
        if raw_path in result:
            raise ValueError(
                f"Дублирующая запись для {raw_path!r} в {APPROVED_TESTS_FILENAME}"
            )
        result[raw_path] = (raw_sha, raw_reason.strip())
    return result


def _read_base_file_sha256(
    repo_root: Path, prefix: str, rel_path: str, base_ref: str
) -> str:
    """Читает базовую версию файла из git (`<base_ref>:<path>`) и возвращает SHA-256."""
    git_path = f"{prefix}{rel_path}"
    proc = run_git_bytes(["show", f"{base_ref}:{git_path}"], repo_root)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(
            f"Не удалось прочитать базовую версию {rel_path} на {base_ref}: {err}"
        )
    return compute_normalized_sha256(proc.stdout)


def approve_test_changes(
    repo_root: Path,
    prefix: str,
    slug: str,
    raw_paths: list[str],
    reason: str,
    *,
    base_ref: str | None = None,
) -> Path:
    """Записывает или дополняет `changes/<slug>/approved_tests.json`.

    Команду запускает **только пользователь** после согласования причины правки
    защищённых тестов. Для каждого файла фиксируется SHA-256 его базовой версии
    на `merge-base main HEAD` (или `HEAD`) и текст причины.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        slug: имя папки задачи в `server/changes/`.
        raw_paths: список путей защищённых тестов.
        reason: непустая причина внесения изменений.
        base_ref: явная git-ссылка или `None` (авто `merge-base main HEAD` / `HEAD`).

    Returns:
        Путь к записанному файлу `approved_tests.json`.
    """
    clean_slug = validate_change_slug(slug)
    clean_reason = reason.strip()
    if not clean_reason:
        raise ValueError("Причина правки (--reason / REASON) не может быть пустой")
    if not raw_paths:
        raise ValueError("Не указан ни один путь к защищённому тесту (--file / FILE)")

    change_dir = repo_root / f"{prefix}changes" / clean_slug
    if not change_dir.is_dir():
        raise ValueError(f"Папка задачи не найдена: {change_dir}")

    ref = resolve_diff_ref(repo_root, base_ref)
    if not ref:
        raise ValueError(
            "Не удалось определить базовый git ref (в репозитории ещё нет HEAD)"
        )

    manifest_path = change_dir / APPROVED_TESTS_FILENAME
    entries: dict[str, tuple[str, str]] = {}
    if manifest_path.is_file():
        entries = parse_approved_tests_manifest(
            manifest_path.read_text(encoding="utf-8")
        )

    for raw_path in raw_paths:
        rel_path = _normalize_server_test_path(raw_path, prefix)
        if not is_protected_test_file(rel_path):
            category = classify_test_category(rel_path)
            raise ValueError(
                f"Файл {rel_path!r} (категория: {category or 'не тест'}) не относится "
                "к защищённым тестовым группам 1–4; одобрение не требуется"
            )
        base_sha = _read_base_file_sha256(repo_root, prefix, rel_path, ref)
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


def _parse_approved_tests_name_status(
    output: str, prefix: str
) -> list[tuple[str, str]]:
    """Извлекает пары `(status, rel_path)` для `approved_tests.json` из `git diff`."""
    entries: list[tuple[str, str]] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        for raw_path in parts[1:]:
            rel = to_server_rel(raw_path, prefix)
            if rel and APPROVED_TESTS_REL_PATH_RE.match(rel):
                entries.append((status, rel))
    return entries


def _check_approved_tests_head_protection(
    repo_root: Path,
    prefix: str,
) -> tuple[list[str], set[str]]:
    """Блокирует любые незакоммиченные изменения `changes/*/approved_tests.json`.

    Проверка ведётся строго относительно `HEAD` (working tree + staged + untracked).
    Единственное исключение — полное удаление папки `changes/<slug>/` при закрытии
    задачи. Возвращает `(violations, dirty_manifests)`.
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
    staged_entries = _parse_approved_tests_name_status(staged_proc.stdout, prefix)

    wt_entries: list[tuple[str, str]] = []
    if head_exists:
        wt_proc = run_git(
            ["diff", "--name-status", "HEAD", "--", changes_scope], repo_root
        )
        if wt_proc.returncode != 0:
            raise RuntimeError(f"git diff HEAD failed: {wt_proc.stderr.strip()}")
        wt_entries = _parse_approved_tests_name_status(wt_proc.stdout, prefix)

    untracked_proc = run_git(
        ["ls-files", "--others", "--exclude-standard", "--", changes_scope],
        repo_root,
    )
    if untracked_proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked_proc.stderr.strip()}")
    untracked_entries: list[tuple[str, str]] = []
    for raw_path in untracked_proc.stdout.splitlines():
        rel = to_server_rel(raw_path, prefix)
        if rel and APPROVED_TESTS_REL_PATH_RE.match(rel):
            untracked_entries.append(("?", rel))

    staged_deleted_paths = {rel for status, rel in staged_entries if status == "D"}
    all_entries = list(
        dict.fromkeys([*staged_entries, *wt_entries, *untracked_entries])
    )

    violations: list[str] = []
    dirty_manifests: set[str] = set()
    for status, rel_path in all_entries:
        match = APPROVED_TESTS_REL_PATH_RE.match(rel_path)
        if not match:
            continue
        slug = match.group(1)
        if status == "D" and is_full_change_dir_removal(
            repo_root,
            prefix,
            slug,
            staged_deleted=rel_path in staged_deleted_paths,
        ):
            continue
        dirty_manifests.add(rel_path)
        violations.append(
            f"Незакоммиченное изменение защищённого {APPROVED_TESTS_FILENAME} "
            f"относительно HEAD ({status}): {rel_path}"
        )
    return violations, dirty_manifests


def _list_committed_approved_manifests(repo_root: Path, prefix: str) -> list[str]:
    """Возвращает пути всех `changes/*/approved_tests.json`, закоммиченных в `HEAD`."""
    head_exists = run_git(["rev-parse", "--verify", "HEAD"], repo_root).returncode == 0
    if not head_exists:
        return []
    proc = run_git(
        ["ls-tree", "-r", "--name-only", "HEAD", "--", f"{prefix}changes"],
        repo_root,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-tree failed: {proc.stderr.strip()}")
    manifests: list[str] = []
    for raw_path in proc.stdout.splitlines():
        rel = to_server_rel(raw_path, prefix)
        if rel and APPROVED_TESTS_REL_PATH_RE.match(rel):
            manifests.append(rel)
    return sorted(set(manifests))


def check_approved_tests(
    repo_root: Path,
    prefix: str,
    base_ref: str | None = None,
) -> tuple[list[str], set[str]]:
    """Проверяет все `changes/*/approved_tests.json` и собирает одобренные пути.

    Одобрения читаются строго из коммита `HEAD` (не из working tree), чтобы:
    1. незакоммиченные правки агента никогда не выдавали разрешение;
    2. удаление папки `changes/<slug>/` при закрытии задачи не ломало финальный
       `make verify` на тех же согласованных правках тестов.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовый git ref или `None`.

    Returns:
        Кортеж `(violations, approved_test_paths)`.
    """
    violations, dirty_manifests = _check_approved_tests_head_protection(
        repo_root, prefix
    )
    approved_paths: set[str] = set()
    ref = resolve_diff_ref(repo_root, base_ref)

    for rel_manifest in _list_committed_approved_manifests(repo_root, prefix):
        if rel_manifest in dirty_manifests:
            continue
        git_manifest = f"{prefix}{rel_manifest}"
        show_proc = run_git_bytes(["show", f"HEAD:{git_manifest}"], repo_root)
        if show_proc.returncode != 0:
            err = show_proc.stderr.decode("utf-8", errors="replace").strip()
            violations.append(f"Не удалось прочитать {rel_manifest} из HEAD: {err}")
            continue
        try:
            entries = parse_approved_tests_manifest(show_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            violations.append(f"Битый {rel_manifest}: {exc}")
            continue

        if not ref:
            violations.append(
                f"Не удалось определить базовый git ref для проверки {rel_manifest}"
            )
            continue

        for test_path, (expected_sha, _reason) in entries.items():
            try:
                actual_sha = _read_base_file_sha256(repo_root, prefix, test_path, ref)
            except ValueError as exc:
                violations.append(
                    f"Ошибка проверки {rel_manifest} ({test_path}): {exc}"
                )
                continue
            if actual_sha != expected_sha:
                violations.append(
                    f"Несовпадающий base_sha256 в {rel_manifest} для {test_path} "
                    f"(перевыпустите одобрение через make approve-test-change)"
                )
                continue
            approved_paths.add(test_path)

    return list(dict.fromkeys(violations)), approved_paths


def main(argv: list[str] | None = None) -> int:
    """CLI-точка входа для `make approve-test-change`."""
    parser = argparse.ArgumentParser(
        description="Одобрение правок защищённых тестов групп 1–4 (только пользователь)"
    )
    parser.add_argument("--change", required=True, help="Имя папки в server/changes/")
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        help=(
            "Путь к защищённому тесту (относительно server/; можно повторять "
            "или через запятую)"
        ),
    )
    parser.add_argument(
        "--reason",
        required=True,
        help="Обязательная причина внесения изменений в защищённый тест",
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
        manifest_path = approve_test_changes(
            repo_root,
            prefix,
            args.change,
            raw_paths,
            args.reason,
            base_ref=args.base,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"TEST APPROVAL ERROR: {exc}", file=sys.stderr)
        return 1

    rel_manifest = manifest_path.relative_to(repo_root).as_posix()
    print(f"TEST CHANGE APPROVED: записан {manifest_path}")
    print(
        f"Закоммитьте {rel_manifest} перед запуском make verify:\n"
        f"  git add {rel_manifest}\n"
        f"  git commit -m 'Одобрена правка защищённых тестов ({args.change})'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
