"""
AST-проверки инвариантов конкурентности БД в критичных роутах и `src/backend.py`.
Предотвращает повторение гонок отзыва токенов (без `lock_user=True` и `rollback`)
и AB-BA дедлоков при пакетном обновлении связей пользователей без пред-блокировки.
"""

from __future__ import annotations

import ast
from pathlib import Path

from quality_checks import SERVER_ROOT

# Вызовы, меняющие состояние токенов/безопасности пользователя и требующие
# последовательной сериализации через блокировку строки пользователя в БД.
SENSITIVE_BARE_CALLS: frozenset[str] = frozenset(
    {
        "revoke_all_tokens",
        "revoke_refresh_token",
        "revoke_access_token",
    }
)
SENSITIVE_BACKEND_METHODS: frozenset[str] = frozenset(
    {
        "logout",
        "delete_user",
        "change_password",
        "change_email",
    }
)
USER_RELATION_FUNCS: frozenset[str] = frozenset({"sub_user", "block_user"})

_ITERATOR_NODES = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)
_COMP_NODES = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _iter_own_nodes(node: ast.AST) -> list[ast.AST]:
    """Собирает узлы тела функции/блока, не заходя во вложенные def/class."""
    nodes: list[ast.AST] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        nodes.append(child)
        nodes.extend(_iter_own_nodes(child))
    return nodes


def _get_sensitive_call_name(call: ast.Call) -> str | None:
    """Возвращает имя критичного auth/account-вызова или `None`."""
    func = call.func
    if isinstance(func, ast.Name):
        if func.id in SENSITIVE_BARE_CALLS or func.id in SENSITIVE_BACKEND_METHODS:
            return func.id
        return None
    if isinstance(func, ast.Attribute):
        if func.attr in SENSITIVE_BARE_CALLS:
            return func.attr
        if (
            func.attr in SENSITIVE_BACKEND_METHODS
            and isinstance(func.value, ast.Name)
            and func.value.id == "backend"
        ):
            return f"backend.{func.attr}"
    return None


def _is_require_auth_call(call: ast.Call) -> bool:
    """Проверяет, является ли вызов обращением к `require_auth(...)`."""
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == "require_auth"
    return isinstance(func, ast.Attribute) and func.attr == "require_auth"


def _has_lock_user_true(call: ast.Call) -> bool:
    """Проверяет наличие `lock_user=True` в аргументах `require_auth(...)`."""
    for kw in call.keywords:
        if (
            kw.arg == "lock_user"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is True
        ):
            return True
    return False


def _extract_session_var(call: ast.Call) -> str:
    """Извлекает имя переменной сессии из первого аргумента `require_auth(...)`."""
    if call.args and isinstance(call.args[0], ast.Name):
        return call.args[0].id
    for kw in call.keywords:
        if kw.arg == "session" and isinstance(kw.value, ast.Name):
            return kw.value.id
    return "session"


def _extract_auth_error_var(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> str | None:
    """Ищет переменную `auth_error` из распаковки `_, err = require_auth(...)`."""
    for node in _iter_own_nodes(func_node):
        if not isinstance(node, ast.Assign):
            continue
        if not isinstance(node.value, ast.Call) or not _is_require_auth_call(
            node.value
        ):
            continue
        for target in node.targets:
            if (
                isinstance(target, (ast.Tuple, ast.List))
                and len(target.elts) >= 2
                and isinstance(target.elts[1], ast.Name)
            ):
                return target.elts[1].id
    return None


def _is_err_check(test: ast.expr, err_var: str) -> bool:
    """Проверяет, тестирует ли условие `if` наличие ошибки `err_var`."""
    if isinstance(test, ast.Name):
        return test.id == err_var
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        op = test.ops[0]
        if isinstance(op, (ast.IsNot, ast.NotEq)):
            has_err = isinstance(test.left, ast.Name) and test.left.id == err_var
            has_none = (
                len(test.comparators) == 1
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None
            )
            return has_err and has_none
    return False


def _is_rollback_call(stmt: ast.stmt, session_var: str) -> bool:
    """Проверяет, является ли оператор вызовом `<session_var>.rollback()`."""
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return False
    func = stmt.value.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "rollback"
        and isinstance(func.value, ast.Name)
        and func.value.id == session_var
    )


def _block_guarantees_rollback(stmts: list[ast.stmt], session_var: str) -> bool:
    """Проверяет, что до любого возможного `return` вызывается `rollback()`."""
    for stmt in stmts:
        if _is_rollback_call(stmt, session_var):
            return True
        if any(isinstance(sub, ast.Return) for sub in ast.walk(stmt)):
            # Любой прямой или условный return до rollback оставляет lock открытым.
            return False
    return False


def _has_rollback_before_return(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    err_var: str,
    session_var: str,
) -> bool:
    """Проверяет `rollback()` до `return` во всех ветках `if <err_var>:`."""
    checked = False
    for node in _iter_own_nodes(func_node):
        if not isinstance(node, ast.If) or not _is_err_check(node.test, err_var):
            continue
        checked = True
        if not _block_guarantees_rollback(node.body, session_var):
            return False
    return checked


def _check_route_function(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    rel_path: str,
) -> list[str]:
    """Проверяет одну функцию роута на `lock_user=True` и `session.rollback()`."""
    sensitive_calls: list[str] = []
    auth_calls: list[ast.Call] = []
    for node in _iter_own_nodes(func_node):
        if not isinstance(node, ast.Call):
            continue
        sensitive = _get_sensitive_call_name(node)
        if sensitive:
            sensitive_calls.append(sensitive)
        if _is_require_auth_call(node):
            auth_calls.append(node)

    if not sensitive_calls or not auth_calls:
        return []

    findings: list[str] = []
    calls_label = ", ".join(dict.fromkeys(sensitive_calls))
    err_var = _extract_auth_error_var(func_node)
    for auth_call in auth_calls:
        if not _has_lock_user_true(auth_call):
            findings.append(
                f"{rel_path}:{auth_call.lineno}: {func_node.name} вызывает "
                f"{calls_label}, но require_auth без lock_user=True"
            )
        session_var = _extract_session_var(auth_call)
        if err_var is None:
            findings.append(
                f"{rel_path}:{auth_call.lineno}: {func_node.name} вызывает "
                f"{calls_label}, но require_auth не распакован для "
                f"{session_var}.rollback()"
            )
        elif not _has_rollback_before_return(func_node, err_var, session_var):
            findings.append(
                f"{rel_path}:{auth_call.lineno}: {func_node.name} вызывает "
                f"{calls_label}, но при {err_var} не вызывает "
                f"{session_var}.rollback() до return"
            )
    return findings


def _check_critical_routes(root: Path) -> list[str]:
    """Проверяет все роуты в `src/api/routes/` на инварианты auth-блокировки."""
    routes_dir = root / "src" / "api" / "routes"
    if not routes_dir.is_dir():
        return []
    findings: list[str] = []
    for route_file in sorted(routes_dir.glob("*.py")):
        if route_file.name == "__init__.py":
            continue
        rel_path = route_file.relative_to(root).as_posix()
        tree = ast.parse(route_file.read_text(encoding="utf-8"), filename=rel_path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                findings.extend(_check_route_function(node, rel_path))
    return findings


def _contains_user_relation_ref(node: ast.AST) -> bool:
    """Проверяет, содержит ли узел ссылку на `sub_user` или `block_user` в scope."""
    nodes = (
        [node, *_iter_own_nodes(node)]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        else list(ast.walk(node))
    )
    for sub in nodes:
        if isinstance(sub, ast.Attribute) and sub.attr in USER_RELATION_FUNCS:
            return True
        if isinstance(sub, ast.Name) and sub.id in USER_RELATION_FUNCS:
            return True
    return False


def _is_lock_targets_call(node: ast.AST) -> bool:
    """Проверяет, является ли узел вызовом `lock_user_and_targets(...)`."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "lock_user_and_targets"
    return isinstance(func, ast.Attribute) and func.attr == "lock_user_and_targets"


def _collect_top_iterators(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[ast.AST]:
    """Собирает циклы и comprehensions текущего scope функции."""
    return [
        node for node in _iter_own_nodes(func_node) if isinstance(node, _ITERATOR_NODES)
    ]


def _collect_unconditional_locks(stmts: list[ast.stmt]) -> list[ast.Call]:
    """Ищет безусловные вызовы `lock_user_and_targets(...)` вне циклов и ветвлений."""
    calls: list[ast.Call] = []
    for stmt in stmts:
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            calls.extend(_collect_unconditional_locks(stmt.body))
            continue
        if isinstance(
            stmt,
            (
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.If,
                ast.Try,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
            ),
        ):
            continue
        for sub in ast.walk(stmt):
            if isinstance(sub, (ast.Lambda, *_COMP_NODES)):
                continue
            if _is_lock_targets_call(sub) and isinstance(sub, ast.Call):
                calls.append(sub)
    return calls


def _collect_relation_containers(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    """Собирает имена переменных, которым присвоены `sub_user`/`block_user`."""
    container_vars: set[str] = set()
    for node in _iter_own_nodes(func_node):
        if isinstance(node, ast.Assign) and _contains_user_relation_ref(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    container_vars.add(target.id)
        elif (
            isinstance(node, ast.AnnAssign)
            and node.value is not None
            and isinstance(node.target, ast.Name)
            and _contains_user_relation_ref(node.value)
        ):
            container_vars.add(node.target.id)
    return container_vars


def _find_earliest_relation_iterator(
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    iterators: list[ast.AST],
) -> ast.AST:
    """Находит самый ранний цикл или comprehension, обновляющий связи."""
    container_vars = _collect_relation_containers(func_node)
    matched: list[ast.AST] = []
    for it in iterators:
        if _contains_user_relation_ref(it) or (
            container_vars
            and any(
                isinstance(sub, ast.Name) and sub.id in container_vars
                for sub in ast.walk(it)
            )
        ):
            matched.append(it)
    candidates = matched or iterators
    return min(candidates, key=lambda item: getattr(item, "lineno", 0))


def _check_backend_batch_relations(root: Path) -> list[str]:
    """Проверяет `src/backend.py` на пред-блокировку до цикла связей."""
    backend_file = root / "src" / "backend.py"
    if not backend_file.is_file():
        return []
    rel_path = backend_file.relative_to(root).as_posix()
    tree = ast.parse(backend_file.read_text(encoding="utf-8"), filename=rel_path)
    findings: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not _contains_user_relation_ref(node):
            continue
        iterators = _collect_top_iterators(node)
        if not iterators:
            # Одиночный вызов без цикла/comprehension не является пакетным.
            continue
        earliest = _find_earliest_relation_iterator(node, iterators)
        earliest_line = getattr(earliest, "lineno", 0)
        outer_locks = _collect_unconditional_locks(node.body)
        if not any(call.lineno < earliest_line for call in outer_locks):
            findings.append(
                f"{rel_path}:{node.lineno}: {node.name} обновляет связи пользователей "
                "в цикле без безусловного rows.lock_user_and_targets(...) до него"
            )
    return findings


def collect_concurrency_findings(server_root: Path | None = None) -> list[str]:
    """Ищет нарушения правил конкурентности БД в критичных роутах и `src/backend.py`.

    Args:
        server_root: корень `server/` (по умолчанию `quality_checks.SERVER_ROOT`).

    Returns:
        Список строковых описаний нарушений.
    """
    root = server_root or SERVER_ROOT
    findings = _check_critical_routes(root)
    findings.extend(_check_backend_batch_relations(root))
    return findings
