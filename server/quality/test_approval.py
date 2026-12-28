"""
Классификация тестов по 5 категориям и общие примитивы Human Gate одобрения
(`server/changes/<slug>/approved_tests.json` и `approved_protected.json`).

Категории тестов:
- `spec` (`tests/spec/**`) — требования из `server/specs/` и `decisions/`
  (защищена);
- `security` (`tests/security/**`) — атомарность, конкурентность, безопасность
  (защищена);
- `infra` (`tests/infra/**`) — производительность (`perf/`) и инфраструктура
  (`ops/`) (защищена);
- `quality` (`tests/quality/**`, `quality/tests/**`) — проверки качества кода
  (защищена);
- `internal` (`app/**/tests/**`) — внутренние unit-тесты (свободно редактируема).

Одобрение правок защищённых групп 1–4 фиксируется **только пользователем**
командой `make approve-test-change CHANGE=<slug> FILE=<path> REASON="..."` и
коммитится в Git. `quality/guard.py` проверяет `approved_tests.json` строго
относительно `HEAD` (как `approved.sha256` в `quality/spec_guard.py`), чтобы
агент не мог самостоятельно создать или подменить одобрение.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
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
INTERNAL_TEST_FILE_RE = re.compile(r"^app/(?:.+/)?tests(?:/[^/]+)+\.py$")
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


def normalize_server_rel_path(
    raw_path: str, prefix: str, *, label: str = "файла"
) -> str:
    """Нормализует путь файла от `server/` и отклоняет path traversal/каталоги."""
    clean = raw_path.strip().replace("\\", "/").removeprefix("./")
    if prefix and clean.startswith(prefix):
        clean = clean[len(prefix) :]
    elif not prefix and clean.startswith("server/"):
        clean = clean[len("server/") :]
    if (
        not clean
        or clean.startswith("/")
        or clean.endswith("/")
        or "\x00" in clean
        or any(part in ("", ".", "..") for part in clean.split("/"))
    ):
        raise ValueError(f"Некорректный путь {label}: {raw_path!r}")
    return clean


def _validate_manifest_entry(
    item: object,
    idx: int,
    *,
    is_allowed_path: Callable[[str], bool],
    path_error_hint: str,
    allow_null_sha: bool,
) -> tuple[str, str | None, str]:
    """Валидирует один элемент массива `entries` в JSON-манифесте одобрения."""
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
        or raw_path.endswith("/")
        or "\\" in raw_path
        or "\x00" in raw_path
        or any(part in ("", ".", "..") for part in raw_path.split("/"))
    ):
        raise ValueError(f"В {ctx} некорректный путь 'path': {raw_path!r}")
    if not is_allowed_path(raw_path):
        raise ValueError(f"В {ctx} путь {raw_path!r} {path_error_hint}")

    sha_val: str | None
    if allow_null_sha and raw_sha is None:
        sha_val = None
    elif isinstance(raw_sha, str) and SHA256_HEX_RE.match(raw_sha):
        sha_val = raw_sha
    else:
        expected = (
            "64-символьным SHA-256 hex или null (для нового файла)"
            if allow_null_sha
            else "64-символьным SHA-256 hex"
        )
        raise ValueError(f"В {ctx} поле 'base_sha256' должно быть {expected}")

    if not isinstance(raw_reason, str) or not raw_reason.strip():
        raise ValueError(f"В {ctx} поле 'reason' обязательно и не может быть пустым")
    return raw_path, sha_val, raw_reason.strip()


def parse_approval_manifest(
    raw_text: str,
    *,
    filename: str,
    is_allowed_path: Callable[[str], bool],
    path_error_hint: str,
    allow_null_sha: bool,
) -> dict[str, tuple[str | None, str]]:
    """Строго разбирает и валидирует JSON-манифест одобрения Human Gate.

    Args:
        raw_text: содержимое JSON-файла.
        filename: имя файла манифеста для сообщений об ошибках.
        is_allowed_path: предикат допустимости пути `path`.
        path_error_hint: текст ошибки при несоответствии пути.
        allow_null_sha: разрешать ли `base_sha256: null` (для новых файлов).

    Returns:
        Словарь `{path: (base_sha256_or_none, reason)}`.
    """
    try:
        parsed: object = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Некорректный JSON в {filename}: {exc}") from exc

    if not isinstance(parsed, dict) or set(parsed.keys()) != {"entries"}:
        raise ValueError(
            f"{filename} должен быть JSON-объектом с единственным ключом 'entries'"
        )
    raw_entries = parsed["entries"]
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValueError(f"Поле 'entries' в {filename} должно быть непустым списком")

    result: dict[str, tuple[str | None, str]] = {}
    for idx, item in enumerate(raw_entries):
        path, sha_val, reason = _validate_manifest_entry(
            item,
            idx,
            is_allowed_path=is_allowed_path,
            path_error_hint=path_error_hint,
            allow_null_sha=allow_null_sha,
        )
        if path in result:
            raise ValueError(f"Дублирующая запись для {path!r} в {filename}")
        result[path] = (sha_val, reason)
    return result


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
    raw_map = parse_approval_manifest(
        raw_text,
        filename=APPROVED_TESTS_FILENAME,
        is_allowed_path=is_protected_test_file,
        path_error_hint="не относится к защищённым группам тестов 1–4",
        allow_null_sha=False,
    )
    result: dict[str, tuple[str, str]] = {}
    for path, (sha, reason) in raw_map.items():
        if sha is None:
            raise ValueError(
                f"В {APPROVED_TESTS_FILENAME} для {path!r} не допускается null"
            )
        result[path] = (sha, reason)
    return result


def read_base_file_sha256(
    repo_root: Path,
    prefix: str,
    rel_path: str,
    base_ref: str,
    *,
    allow_missing: bool = False,
) -> str | None:
    """Читает базовую версию файла из git (`<base_ref>:<path>`) и возвращает SHA-256.

    Предварительная проверка через `git ls-tree` отличает реальное отсутствие
    файла на базе (для новых защищённых файлов с `base_sha256: null`) от битого
    `base_ref` или каталога по указанному пути.
    """
    git_path = f"{prefix}{rel_path}"
    ls_proc = run_git(
        ["ls-tree", "-z", "--full-tree", base_ref, "--", git_path], repo_root
    )
    if ls_proc.returncode != 0:
        raise ValueError(
            f"Не удалось проверить базовую версию {rel_path} на {base_ref}: "
            f"{ls_proc.stderr.strip()}"
        )
    if not ls_proc.stdout:
        if allow_missing:
            return None
        raise ValueError(f"Файл {rel_path} отсутствует на базе {base_ref}")

    first_entry = ls_proc.stdout.split("\x00", 1)[0]
    header = first_entry.split("\t", 1)[0].split()
    if len(header) < 2 or header[1] != "blob":
        raise ValueError(
            f"Путь {rel_path} на базе {base_ref} не является обычным файлом"
        )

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
        rel_path = normalize_server_rel_path(raw_path, prefix, label="тестового файла")
        if not is_protected_test_file(rel_path):
            category = classify_test_category(rel_path)
            raise ValueError(
                f"Файл {rel_path!r} (категория: {category or 'не тест'}) не относится "
                "к защищённым тестовым группам 1–4; одобрение не требуется"
            )
        base_sha = read_base_file_sha256(
            repo_root, prefix, rel_path, ref, allow_missing=False
        )
        if base_sha is None:
            raise ValueError(f"Файл {rel_path} отсутствует на базе {ref}")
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


def _parse_manifest_name_status(
    output: str, prefix: str, rel_path_re: re.Pattern[str]
) -> list[tuple[str, str]]:
    """Извлекает пары `(status, rel_path)` для манифеста одобрения из `git diff`."""
    entries: list[tuple[str, str]] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        for raw_path in parts[1:]:
            rel = to_server_rel(raw_path, prefix)
            if rel and rel_path_re.match(rel):
                entries.append((status, rel))
    return entries


def check_manifest_head_protection(
    repo_root: Path,
    prefix: str,
    *,
    filename: str,
    rel_path_re: re.Pattern[str],
) -> tuple[list[str], set[str]]:
    """Блокирует любые незакоммиченные изменения `changes/*/<filename>`.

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
    staged_entries = _parse_manifest_name_status(
        staged_proc.stdout, prefix, rel_path_re
    )

    wt_entries: list[tuple[str, str]] = []
    if head_exists:
        wt_proc = run_git(
            ["diff", "--name-status", "HEAD", "--", changes_scope], repo_root
        )
        if wt_proc.returncode != 0:
            raise RuntimeError(f"git diff HEAD failed: {wt_proc.stderr.strip()}")
        wt_entries = _parse_manifest_name_status(wt_proc.stdout, prefix, rel_path_re)

    untracked_proc = run_git(
        ["ls-files", "--others", "--exclude-standard", "--", changes_scope],
        repo_root,
    )
    if untracked_proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {untracked_proc.stderr.strip()}")
    untracked_entries: list[tuple[str, str]] = []
    for raw_path in untracked_proc.stdout.splitlines():
        rel = to_server_rel(raw_path, prefix)
        if rel and rel_path_re.match(rel):
            untracked_entries.append(("?", rel))

    staged_deleted_paths = {rel for status, rel in staged_entries if status == "D"}
    all_entries = list(
        dict.fromkeys([*staged_entries, *wt_entries, *untracked_entries])
    )

    violations: list[str] = []
    dirty_manifests: set[str] = set()
    for status, rel_path in all_entries:
        match = rel_path_re.match(rel_path)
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
            f"Незакоммиченное изменение защищённого {filename} "
            f"относительно HEAD ({status}): {rel_path}"
        )
    return violations, dirty_manifests


def list_committed_manifests(
    repo_root: Path, prefix: str, *, rel_path_re: re.Pattern[str]
) -> list[str]:
    """Возвращает пути всех `changes/*/<manifest>`, закоммиченных в `HEAD`."""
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
        if rel and rel_path_re.match(rel):
            manifests.append(rel)
    return sorted(set(manifests))


def check_committed_manifests(
    repo_root: Path,
    prefix: str,
    base_ref: str | None,
    *,
    filename: str,
    rel_path_re: re.Pattern[str],
    parse_manifest: Callable[[str], dict[str, tuple[str | None, str]]],
    allow_null_sha: bool,
    approve_cmd: str,
) -> tuple[list[str], set[str]]:
    """Проверяет все `changes/*/<filename>` из `HEAD` и собирает одобренные пути.

    Одобрения читаются строго из коммита `HEAD` (не из working tree), чтобы:
    1. незакоммиченные правки агента никогда не выдавали разрешение;
    2. удаление папки `changes/<slug>/` при закрытии задачи не ломало финальный
       `make verify` на тех же согласованных правках.
    """
    violations, dirty_manifests = check_manifest_head_protection(
        repo_root, prefix, filename=filename, rel_path_re=rel_path_re
    )
    approved_paths: set[str] = set()
    ref = resolve_diff_ref(repo_root, base_ref)

    for rel_manifest in list_committed_manifests(
        repo_root, prefix, rel_path_re=rel_path_re
    ):
        if rel_manifest in dirty_manifests:
            continue
        git_manifest = f"{prefix}{rel_manifest}"
        show_proc = run_git_bytes(["show", f"HEAD:{git_manifest}"], repo_root)
        if show_proc.returncode != 0:
            err = show_proc.stderr.decode("utf-8", errors="replace").strip()
            violations.append(f"Не удалось прочитать {rel_manifest} из HEAD: {err}")
            continue
        try:
            entries = parse_manifest(show_proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            violations.append(f"Битый {rel_manifest}: {exc}")
            continue

        if not ref:
            violations.append(
                f"Не удалось определить базовый git ref для проверки {rel_manifest}"
            )
            continue

        for target_path, (expected_sha, _reason) in entries.items():
            try:
                actual_sha = read_base_file_sha256(
                    repo_root,
                    prefix,
                    target_path,
                    ref,
                    allow_missing=allow_null_sha,
                )
            except ValueError as exc:
                violations.append(
                    f"Ошибка проверки {rel_manifest} ({target_path}): {exc}"
                )
                continue
            if expected_sha is None:
                if actual_sha is not None:
                    violations.append(
                        f"В {rel_manifest} для {target_path} указан base_sha256: null, "
                        f"но файл уже существует на базе {ref} "
                        f"(перевыпустите одобрение через {approve_cmd})"
                    )
                    continue
                approved_paths.add(target_path)
                continue
            if actual_sha != expected_sha:
                violations.append(
                    f"Несовпадающий base_sha256 в {rel_manifest} для {target_path} "
                    f"(перевыпустите одобрение через {approve_cmd})"
                )
                continue
            approved_paths.add(target_path)

    return list(dict.fromkeys(violations)), approved_paths


def check_approved_tests(
    repo_root: Path,
    prefix: str,
    base_ref: str | None = None,
) -> tuple[list[str], set[str]]:
    """Проверяет все `changes/*/approved_tests.json` и собирает одобренные пути.

    Args:
        repo_root: корень git-репозитория.
        prefix: префикс `server/` в репозитории.
        base_ref: базовый git ref или `None`.

    Returns:
        Кортеж `(violations, approved_test_paths)`.
    """

    def _parse(raw: str) -> dict[str, tuple[str | None, str]]:
        return {
            path: (sha, reason)
            for path, (sha, reason) in parse_approved_tests_manifest(raw).items()
        }

    return check_committed_manifests(
        repo_root,
        prefix,
        base_ref,
        filename=APPROVED_TESTS_FILENAME,
        rel_path_re=APPROVED_TESTS_REL_PATH_RE,
        parse_manifest=_parse,
        allow_null_sha=False,
        approve_cmd="make approve-test-change",
    )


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
