"""
Генератор компактной сводки `quality/.cache/audit_snapshot.md` для периодического
архитектурного аудита (`make audit-prep`).
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
import copy
import hashlib
from importlib import metadata
import json
from pathlib import Path
import re
import shutil
import sys

from quality_checks import (
    SERVER_ROOT,
    collect_vulture_findings,
    iter_source_files,
    normalize_path,
    run_tool,
)

CACHE_PATH = SERVER_ROOT / "quality" / ".cache" / "audit_snapshot.md"
REQUIREMENTS_ALLOWLIST = frozenset(
    {
        "mysqlclient",
        "types-requests",
        "black",
        "ruff",
        "mypy",
        "import-linter",
        "vulture",
        "pytest",
    }
)
ADR_HEADER_KEYS = ("title", "status", "implementation", "scope", "areas", "files")
REJECT_LOG_CLASSES = frozenset(
    {
        "db-concurrency",
        "error-contract",
        "breaking-api",
        "scope-creep",
        "weak-tests",
        "adr-mismatch",
        "security",
        "other",
    }
)


def _collect_large_files() -> list[str]:
    """Собирает файлы `src/` и `tests/` длиннее 300 строк."""
    rows: list[str] = []
    for path in iter_source_files(include_tests=True):
        rel = normalize_path(str(path))
        if not rel.startswith(("src/", "tests/")):
            continue
        cnt = len(path.read_text(encoding="utf-8").splitlines())
        if cnt > 300:
            tag = ">400" if cnt > 400 else ">300"
            rows.append(f"- `{rel}`: {cnt} строк ({tag})")
    return rows


def _collect_c901_functions(python_bin: str) -> list[str]:
    """Собирает функции с цикломатической сложностью C901 > 10."""
    proc = run_tool(
        [
            python_bin,
            "-m",
            "ruff",
            "check",
            "--select",
            "C901",
            "--output-format=json",
            "src",
            "tests",
            "start.py",
            "quality",
        ]
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"ruff C901 failed ({proc.returncode}): {proc.stderr.strip()}"
        )
    if not proc.stdout.strip():
        return []
    raw_items: object = json.loads(proc.stdout)
    if not isinstance(raw_items, list):
        return []
    items: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rel = normalize_path(str(item.get("filename", "")))
        loc = item.get("location")
        row = int(loc["row"]) if isinstance(loc, dict) else 0
        msg = str(item.get("message", ""))
        items.append(f"- `{rel}:{row}` — {msg}")
    return items


def _collect_import_linter_lines(python_bin: str) -> list[str]:
    """Запускает `lint-imports` и возвращает краткую сводку."""
    local_il = Path(python_bin).parent / "lint-imports"
    il_bin = str(local_il) if local_il.exists() else shutil.which("lint-imports")
    if not il_bin:
        return ["- lint-imports не найден"]
    proc = run_tool([il_bin])
    if proc.returncode == 0:
        return ["- `import-linter`: OK (0 нарушений)"]
    out = f"{proc.stdout}\n{proc.stderr}".strip()
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return [f"- `{ln}`" for ln in lines[-10:]] or [
        "- `import-linter` завершился с ошибкой"
    ]


def _collect_imported_roots() -> set[str]:
    """Собирает все корневые импортируемые модули из кода проекта."""
    roots: set[str] = set()
    for path in iter_source_files(include_tests=True):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0].lower())
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0].lower())
    return roots


def _collect_unused_requirements() -> list[str]:
    """Проверяет неиспользуемые пакеты в `deployment/requirements*.txt`."""
    imported = _collect_imported_roots()
    dist_to_mods: dict[str, set[str]] = defaultdict(set)
    for mod_name, dists in metadata.packages_distributions().items():
        for dist in dists:
            dist_to_mods[dist.lower()].add(mod_name.lower())

    findings: list[str] = []
    for req_name in ("requirements.txt", "requirements-dev.txt"):
        req_path = SERVER_ROOT / "deployment" / req_name
        if not req_path.is_file():
            continue
        for raw_line in req_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            pkg = re.split(r"[=<>!~;\[]", line, maxsplit=1)[0].strip().lower()
            if not pkg or pkg in REQUIREMENTS_ALLOWLIST:
                continue
            candidates = dist_to_mods.get(pkg, {pkg.replace("-", "_")})
            if not (candidates & imported):
                findings.append(
                    f"- `deployment/{req_name}`: `{pkg}` не найден в импортах"
                )
    return findings


def _strip_docstring_body(
    body: list[ast.stmt],
) -> list[ast.stmt]:
    """Удаляет ведущий docstring из тела функции для сравнения AST."""
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _normalize_func_hash(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Строит хеш тела функции с нормализацией имён переменных."""
    cloned = copy.deepcopy(node)
    for sub in ast.walk(cloned):
        if isinstance(sub, ast.Name):
            sub.id = "_"
        elif isinstance(sub, ast.arg):
            sub.arg = "_"
    body = _strip_docstring_body(cloned.body)
    payload = "|".join(ast.dump(stmt, include_attributes=False) for stmt in body)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _collect_duplicate_candidates() -> list[str]:
    """Ищет функции-дубликаты в `src/` (без тестов, >= 5 операторов в теле)."""
    groups: dict[str, list[str]] = defaultdict(list)
    for path in iter_source_files(include_tests=False):
        rel = normalize_path(str(path))
        if not rel.startswith("src/"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and len(_strip_docstring_body(node.body)) >= 5
            ):
                digest = _normalize_func_hash(node)
                groups[digest].append(f"`{rel}:{node.lineno}` (`{node.name}`)")
    return [
        f"- Дубль AST [{digest}]: {', '.join(locs)}"
        for digest, locs in sorted(groups.items())
        if len(locs) >= 2
    ]


def _collect_grep_inventory() -> list[str]:
    """Собирает grep-инвентарь по блокировкам, транзакциям и except в `src/`."""
    patterns: tuple[tuple[str, re.Pattern[str], str], ...] = (
        ("FOR UPDATE", re.compile(r"FOR\s+UPDATE|with_for_update\(", re.I), "src/"),
        ("FOR SHARE", re.compile(r"FOR\s+SHARE|read=True", re.I), "src/"),
        ("commit(", re.compile(r"\.commit\("), "src/"),
        ("rollback(", re.compile(r"\.rollback\("), "src/"),
        ("session в routes", re.compile(r"\bsession\b"), "src/api/routes/"),
        ("except ", re.compile(r"^\s*except\b"), "src/"),
    )
    hits: dict[str, list[str]] = {label: [] for label, _, _ in patterns}
    for path in iter_source_files(include_tests=False):
        rel = normalize_path(str(path))
        if not rel.startswith("src/"):
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for label, pat, scope_prefix in patterns:
            if not rel.startswith(scope_prefix):
                continue
            for idx, line in enumerate(lines, start=1):
                if pat.search(line):
                    hits[label].append(f"`{rel}:{idx}`")
    rows: list[str] = []
    for label, _, _ in patterns:
        locs = hits[label]
        preview = ", ".join(locs[:15]) + (" ..." if len(locs) > 15 else "")
        rows.append(f"- **{label}** ({len(locs)}): {preview or 'нет'}")
    return rows


def _collect_adr_table() -> list[str]:
    """Собирает таблицу шапок всех ADR из `decisions/*.md`."""
    decisions_dir = SERVER_ROOT / "decisions"
    if not decisions_dir.exists():
        return ["Каталог `decisions/` не найден."]
    rows = [
        "| ADR | title | status | implementation | scope | areas | files |",
        "|---|---|---|---|---|---|---|",
    ]
    for path in sorted(decisions_dir.glob("*.md")):
        meta: dict[str, str] = {k: "" for k in ADR_HEADER_KEYS}
        for line in path.read_text(encoding="utf-8").splitlines()[:20]:
            for key in ADR_HEADER_KEYS:
                if line.startswith(f"{key}:"):
                    meta[key] = line.split(":", 1)[1].strip().replace("|", "/")
        vals = " | ".join(meta[k] for k in ADR_HEADER_KEYS)
        rows.append(f"| `{path.name}` | {vals} |")
    return rows


def _collect_reject_summary() -> list[str]:
    """Собирает сводку повторяющихся классов ошибок из `REJECT_LOG.md`."""
    log_path = SERVER_ROOT / "REJECT_LOG.md"
    if not log_path.is_file():
        return ["- `REJECT_LOG.md` не найден."]
    counts: Counter[str] = Counter()
    open_counts: Counter[str] = Counter()
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith(("| Дата", "|---")):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 5:
            continue
        err_class = cols[2].strip("` ")
        status = cols[4].lower()
        if err_class:
            counts[err_class] += 1
            if status == "open" or status.startswith("open "):
                open_counts[err_class] += 1
    if not counts:
        return ["- Записей в `REJECT_LOG.md` пока нет."]
    rows: list[str] = []
    for err_class, total in counts.most_common():
        open_cnt = open_counts[err_class]
        flag = " **[ESCALATE >= 2]**" if open_cnt >= 2 else ""
        unknown = (
            " [UNKNOWN CLASS]"
            if open_cnt > 0 and err_class not in REJECT_LOG_CLASSES
            else ""
        )
        rows.append(f"- `{err_class}`: всего={total}, open={open_cnt}{flag}{unknown}")
    return rows


def build_audit_snapshot(python_bin: str) -> str:
    """Формирует содержимое `audit_snapshot.md`.

    Args:
        python_bin: путь к интерпретатору Python.

    Returns:
        Текст markdown-сводки для архитектурного аудита.
    """
    vulture_rows = [f"- {f.detail}" for f in collect_vulture_findings(python_bin)]
    sections: list[tuple[str, list[str]]] = [
        ("1. Файлы длиннее 300 / 400 строк", _collect_large_files()),
        ("2. Функции с C901 > 10", _collect_c901_functions(python_bin)),
        (
            "3. Vulture и Import-Linter",
            (vulture_rows or ["- `vulture`: OK (0 находок)"])
            + _collect_import_linter_lines(python_bin),
        ),
        ("4. Лишние/неиспользуемые пакеты", _collect_unused_requirements()),
        ("5. Кандидаты на дублирование AST в src/", _collect_duplicate_candidates()),
        (
            "6. Grep-инвентарь (блокировки, транзакции, except)",
            _collect_grep_inventory(),
        ),
        ("7. Шапки ADR (`decisions/*.md`)", _collect_adr_table()),
        ("8. Сводка `REJECT_LOG.md`", _collect_reject_summary()),
    ]
    parts = ["# Audit Snapshot (`server/`)\n"]
    for title, lines in sections:
        parts.append(f"## {title}")
        parts.extend(lines or ["- Нарушений/кандидатов не найдено."])
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def main() -> int:
    """Генерирует `quality/.cache/audit_snapshot.md`.

    Returns:
        Код завершения: 0 при успехе, 1 при ошибке инструментов анализа.
    """
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        snapshot = build_audit_snapshot(sys.executable)
    except (RuntimeError, json.JSONDecodeError) as exc:
        print(f"AUDIT-PREP ERROR: {exc}", file=sys.stderr)
        return 1
    CACHE_PATH.write_text(snapshot, encoding="utf-8")
    print(f"Audit snapshot сохранён в {normalize_path(str(CACHE_PATH))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
