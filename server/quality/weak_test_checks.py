"""
AST-проверки качества тестов: отлов неоднозначных проверок HTTP-статуса
(включая локальные алиасы `.status_code` и walrus-выражения)
и молчаливого (включая неявный) возврата `None` в хелперах ожидания.
"""

from __future__ import annotations

import ast
from pathlib import Path

from quality_checks import SERVER_ROOT


def _iter_test_files(root: Path) -> list[Path]:
    """Возвращает все тестовые файлы и файлы тестовой инфраструктуры в `root`."""
    files: list[Path] = []
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        for path in tests_dir.rglob("*.py"):
            if "__pycache__" not in path.parts:
                files.append(path)
    src_dir = root / "src"
    if src_dir.is_dir():
        for path in src_dir.rglob("*.py"):
            rel_parts = path.relative_to(root).parts
            if "__pycache__" in rel_parts:
                continue
            if "tests" in rel_parts or path.name == "conftest.py":
                files.append(path)
    return sorted(files)


def _is_status_code_expr(node: ast.AST, status_vars: set[str]) -> bool:
    """Проверяет, является ли узел `.status_code`, walrus или алиасом статуса."""
    if isinstance(node, ast.Attribute) and node.attr == "status_code":
        return True
    if isinstance(node, ast.Name) and node.id in status_vars:
        return True
    if isinstance(node, ast.NamedExpr):
        return _is_status_code_expr(node.value, status_vars)
    return False


def _is_status_code_eq(node: ast.AST, status_vars: set[str]) -> bool:
    """Проверяет сравнение статуса `== ...` в любом порядке операндов."""
    if not isinstance(node, ast.Compare):
        return False
    if not any(isinstance(op, ast.Eq) for op in node.ops):
        return False
    return _is_status_code_expr(node.left, status_vars) or any(
        _is_status_code_expr(comp, status_vars) for comp in node.comparators
    )


def _collect_or_terms(node: ast.BoolOp) -> list[ast.expr]:
    """Разворачивает вложенные `or`-выражения в плоский список дизъюнктов."""
    terms: list[ast.expr] = []
    for val in node.values:
        if isinstance(val, ast.BoolOp) and isinstance(val.op, ast.Or):
            terms.extend(_collect_or_terms(val))
        else:
            terms.append(val)
    return terms


def _check_weak_assert(
    node: ast.Assert,
    rel_path: str,
    status_vars: set[str],
) -> list[str]:
    """Ищет неоднозначные проверки HTTP-статуса (`in`/`or`) внутри `assert`."""
    findings: list[str] = []
    for sub in ast.walk(node.test):
        if (
            isinstance(sub, ast.Compare)
            and _is_status_code_expr(sub.left, status_vars)
            and any(isinstance(op, ast.In) for op in sub.ops)
        ):
            findings.append(
                f"{rel_path}:{node.lineno}: слабый assert status_code in (...)"
            )
        elif (
            isinstance(sub, ast.BoolOp)
            and isinstance(sub.op, ast.Or)
            and sum(
                1
                for val in _collect_or_terms(sub)
                if _is_status_code_eq(val, status_vars)
            )
            >= 2
        ):
            findings.append(
                f"{rel_path}:{node.lineno}: слабый assert status_code == ... or ..."
            )
    return list(dict.fromkeys(findings))


def _update_alias_target(
    target: ast.AST,
    value: ast.AST,
    status_vars: set[str],
) -> None:
    """Обновляет множество алиасов при присваивании (добавляет или сбрасывает)."""
    if isinstance(target, ast.Name):
        if _is_status_code_expr(value, status_vars):
            status_vars.add(target.id)
        else:
            # Переприсваивание другим значением снимает статус с имени переменной.
            status_vars.discard(target.id)
        return
    if isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(
            value.elts
        ):
            for sub_t, sub_v in zip(target.elts, value.elts, strict=True):
                _update_alias_target(sub_t, sub_v, status_vars)
        else:
            for sub_t in target.elts:
                if isinstance(sub_t, ast.Name):
                    status_vars.discard(sub_t.id)


def _apply_walrus_in_expr(expr: ast.AST, status_vars: set[str]) -> None:
    """Обновляет `status_vars` по `:=` внутри выражения (например, `if (c := ...):`)."""
    for sub in ast.walk(expr):
        if isinstance(sub, ast.NamedExpr):
            _update_alias_target(sub.target, sub.value, status_vars)


def _extract_local_bindings(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    """Собирает имена параметров и локально присваиваемых переменных функции."""
    names = {
        a.arg
        for a in (
            *func_node.args.posonlyargs,
            *func_node.args.args,
            *func_node.args.kwonlyargs,
        )
    }
    if func_node.args.vararg:
        names.add(func_node.args.vararg.arg)
    if func_node.args.kwarg:
        names.add(func_node.args.kwarg.arg)
    for child in ast.walk(func_node):
        if child is func_node:
            continue
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            names.add(child.id)
    return names


def _iter_func_returns(node: ast.AST) -> list[ast.Return]:
    """Собирает `return` текущей функции, не заходя во вложенные определения."""
    returns: list[ast.Return] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, ast.Return):
            returns.append(child)
        returns.extend(_iter_func_returns(child))
    return returns


def _annotation_allows_none(ann: ast.AST | None) -> bool:
    """Проверяет, допускает ли аннотация возврата `None` (`| None`, `Optional`)."""
    if ann is None:
        return False
    for sub in ast.walk(ann):
        if isinstance(sub, ast.Constant):
            if sub.value is None:
                return True
            if isinstance(sub.value, str):
                try:
                    parsed = ast.parse(sub.value, mode="eval").body
                except SyntaxError:
                    continue
                if _annotation_allows_none(parsed):
                    return True
        if isinstance(sub, ast.Name) and sub.id == "Optional":
            return True
        if isinstance(sub, ast.Attribute) and sub.attr == "Optional":
            return True
    return False


def _expr_can_return_none(expr: ast.expr | None) -> bool:
    """Проверяет, может ли выражение `return` вернуть `None` (вкл. `IfExp`)."""
    if expr is None:
        return True
    if isinstance(expr, ast.Constant):
        return expr.value is None
    if isinstance(expr, ast.IfExp):
        return _expr_can_return_none(expr.body) or _expr_can_return_none(expr.orelse)
    return False


def _is_fail_call(stmt: ast.stmt) -> bool:
    """Проверяет, является ли оператор вызовом `pytest.fail(...)` / `fail(...)`."""
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return False
    func = stmt.value.func
    if isinstance(func, ast.Name):
        return func.id == "fail"
    return isinstance(func, ast.Attribute) and func.attr == "fail"


def _ends_with_exit(stmts: list[ast.stmt]) -> bool:
    """Проверяет, что все пути блока явно выходят (`return`/`raise`/`fail`)."""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise)) or _is_fail_call(last):
        return True
    if isinstance(last, (ast.With, ast.AsyncWith)):
        return _ends_with_exit(last.body)
    if isinstance(last, ast.If):
        return (
            bool(last.orelse)
            and _ends_with_exit(last.body)
            and _ends_with_exit(last.orelse)
        )
    if isinstance(last, ast.Try):
        if last.finalbody and _ends_with_exit(last.finalbody):
            return True
        body_exits = _ends_with_exit(last.body) or _ends_with_exit(last.orelse)
        return (
            bool(last.handlers)
            and body_exits
            and all(_ends_with_exit(h.body) for h in last.handlers)
        )
    return False


def _check_wait_helper(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    rel_path: str,
) -> str | None:
    """Проверяет, что `wait_for_*` с `stop_when` не возвращает `None` (явно/неявно)."""
    if not node.name.startswith(("_wait_for_", "wait_for_")):
        return None
    arg_names = {
        a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
    }
    if "stop_when" not in arg_names:
        return None
    if _annotation_allows_none(node.returns):
        return f"{rel_path}:{node.lineno}: {node.name} с stop_when допускает None"
    for ret in _iter_func_returns(node):
        if _expr_can_return_none(ret.value):
            return f"{rel_path}:{node.lineno}: {node.name} с stop_when возвращает None"
    if not _ends_with_exit(node.body):
        return f"{rel_path}:{node.lineno}: {node.name} с stop_when может вернуть None"
    return None


def _walk_stmt_blocks(
    stmt: ast.stmt,
    rel_path: str,
    status_vars: set[str],
    findings: list[str],
) -> None:
    """Обходит вложенные блоки составного оператора (if/for/with/try)."""
    if isinstance(stmt, ast.If):
        _apply_walrus_in_expr(stmt.test, status_vars)
        _walk_statements(stmt.body, rel_path, set(status_vars), findings)
        _walk_statements(stmt.orelse, rel_path, set(status_vars), findings)
    elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        _walk_statements(stmt.body, rel_path, status_vars, findings)
        _walk_statements(stmt.orelse, rel_path, status_vars, findings)
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        for item in stmt.items:
            _apply_walrus_in_expr(item.context_expr, status_vars)
        _walk_statements(stmt.body, rel_path, status_vars, findings)
    elif isinstance(stmt, ast.Try):
        _walk_statements(stmt.body, rel_path, status_vars, findings)
        for handler in stmt.handlers:
            _walk_statements(handler.body, rel_path, status_vars, findings)
        _walk_statements(stmt.orelse, rel_path, status_vars, findings)
        _walk_statements(stmt.finalbody, rel_path, status_vars, findings)


def _walk_statements(
    stmts: list[ast.stmt],
    rel_path: str,
    status_vars: set[str],
    findings: list[str],
) -> None:
    """Последовательно обходит операторы, поддерживая актуальный набор алиасов."""
    for stmt in stmts:
        if isinstance(stmt, ast.Assign):
            _apply_walrus_in_expr(stmt.value, status_vars)
            for target in stmt.targets:
                _update_alias_target(target, stmt.value, status_vars)
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            _apply_walrus_in_expr(stmt.value, status_vars)
            _update_alias_target(stmt.target, stmt.value, status_vars)
        elif isinstance(stmt, ast.Assert):
            findings.extend(_check_weak_assert(stmt, rel_path, status_vars))
            _apply_walrus_in_expr(stmt.test, status_vars)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            msg = _check_wait_helper(stmt, rel_path)
            if msg:
                findings.append(msg)
            inner_vars = status_vars - _extract_local_bindings(stmt)
            _walk_statements(stmt.body, rel_path, inner_vars, findings)
        elif isinstance(stmt, ast.ClassDef):
            _walk_statements(stmt.body, rel_path, set(status_vars), findings)
        else:
            _apply_walrus_in_expr(stmt, status_vars)
            _walk_stmt_blocks(stmt, rel_path, status_vars, findings)


def collect_weak_test_findings(server_root: Path | None = None) -> list[str]:
    """Ищет слабые проверки статуса и молчаливый `None` в хелперах ожидания.

    Args:
        server_root: корень `server/` (по умолчанию `quality_checks.SERVER_ROOT`).

    Returns:
        Список строковых описаний нарушений.
    """
    root = server_root or SERVER_ROOT
    findings: list[str] = []
    for path in _iter_test_files(root):
        rel_path = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel_path)
        _walk_statements(tree.body, rel_path, set(), findings)
    return findings
