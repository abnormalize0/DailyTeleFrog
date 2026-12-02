"""
Статический поиск циклических импортов между модулями внутри `src/` (без тестов).
"""

from __future__ import annotations

import ast
from pathlib import Path

from quality_checks import SERVER_ROOT


def _resolve_src_module(path: Path) -> str:
    """Преобразует путь файла внутри `SERVER_ROOT` в пунктирное имя модуля.

    Args:
        path: путь к `.py` файлу внутри `src/`.

    Returns:
        Имя модуля, например `src.api.shared`.
    """
    rel = path.relative_to(SERVER_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_relative_import(
    current_mod: str,
    is_pkg: bool,
    level: int,
    target: str | None,
) -> str:
    """Вычисляет абсолютное имя модуля для относительного импорта.

    Args:
        current_mod: имя текущего модуля.
        is_pkg: является ли текущий файл `__init__.py`.
        level: глубина относительного импорта (количество точек).
        target: имя модуля после точек или `None`.

    Returns:
        Вычисленное имя модуля.
    """
    parts = current_mod.split(".")
    base = parts if is_pkg else parts[:-1]
    trim = level - 1
    prefix = base[: max(0, len(base) - trim)] if trim > 0 else base
    if target:
        return ".".join([*prefix, target])
    return ".".join(prefix)


def _extract_module_imports(path: Path, known_modules: set[str]) -> set[str]:
    """Извлекает внутренние зависимости `src.*` из AST одного файла.

    Args:
        path: путь к `.py` файлу.
        known_modules: множество всех известных модулей `src.*`.

    Returns:
        Множество импортируемых внутренних модулей.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    current_mod = _resolve_src_module(path)
    is_pkg = path.name == "__init__.py"
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in known_modules:
                    deps.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = (
                _resolve_relative_import(current_mod, is_pkg, node.level, node.module)
                if node.level > 0
                else (node.module or "")
            )
            if base in known_modules and base != current_mod:
                deps.add(base)
            for alias in node.names:
                sub = f"{base}.{alias.name}" if base else alias.name
                if sub in known_modules and sub != current_mod:
                    deps.add(sub)
    return deps


def _dfs_cycles(
    node: str,
    graph: dict[str, list[str]],
    state: dict[str, int],
    stack: list[str],
    cycles: list[list[str]],
) -> None:
    """Обходит граф импортов в глубину и фиксирует циклы.

    Args:
        node: текущий модуль.
        graph: список смежности модулей.
        state: состояния посещения (0 — новый, 1 — в стеке, 2 — завершён).
        stack: текущий путь обхода.
        cycles: аккумулятор найденных циклов.

    Returns:
        None
    """
    state[node] = 1
    stack.append(node)
    for nxt in graph.get(node, []):
        if state.get(nxt, 0) == 0:
            _dfs_cycles(nxt, graph, state, stack, cycles)
        elif state.get(nxt) == 1:
            idx = stack.index(nxt)
            cycles.append([*stack[idx:], nxt])
    stack.pop()
    state[node] = 2


def find_import_cycles() -> list[list[str]]:
    """Ищет циклические импорты между модулями внутри `src/` (без тестов).

    Args:
        Нет.

    Returns:
        Список найденных циклов (каждый цикл — список имён модулей).
    """
    src_files = [
        p
        for p in (SERVER_ROOT / "src").rglob("*.py")
        if "__pycache__" not in p.relative_to(SERVER_ROOT).parts
        and "tests" not in p.relative_to(SERVER_ROOT).parts
        and p.name != "conftest.py"
    ]
    mod_to_path = {_resolve_src_module(p): p for p in src_files}
    known = set(mod_to_path)
    graph = {
        mod: sorted(_extract_module_imports(p, known)) for mod, p in mod_to_path.items()
    }
    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []

    for mod in sorted(known):
        if state.get(mod, 0) == 0:
            _dfs_cycles(mod, graph, state, stack, cycles)
    return cycles
