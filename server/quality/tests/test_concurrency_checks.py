"""
Unit-тесты для AST-проверок конкурентности БД (`quality/concurrency_checks.py`),
отслеживания локальных алиасов `.status_code` (`quality/weak_test_checks.py`)
и интеграции `[db-concurrency]` в `quality/quality_gate.py`.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import concurrency_checks
import pytest
import quality_gate
from concurrency_checks import collect_concurrency_findings
from weak_test_checks import collect_weak_test_findings


def _write_route(root: Path, filename: str, code: str) -> None:
    """Создаёт файл роута в `root/src/api/routes/<filename>`."""
    routes_dir = root / "src" / "api" / "routes"
    routes_dir.mkdir(parents=True, exist_ok=True)
    (routes_dir / filename).write_text(code, encoding="utf-8")


def _write_backend(root: Path, code: str) -> None:
    """Создаёт файл `root/src/backend.py`."""
    src_dir = root / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "backend.py").write_text(code, encoding="utf-8")


def _write_test_file(root: Path, filename: str, code: str) -> None:
    """Создаёт тестовый файл в `root/tests/routes/<filename>`."""
    tests_dir = root / "tests" / "routes"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / filename).write_text(code, encoding="utf-8")


def test_critical_routes_positive_and_non_critical_ignored(tmp_path: Path) -> None:
    """Корректные критичные роуты и некритичные роуты без lock_user не дают ошибок."""
    _write_route(
        tmp_path,
        "auth_logout_all.py",
        (
            "def api_auth_logout_all_post():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        auth.revoke_all_tokens(session, username)\n"
        ),
    )
    _write_route(
        tmp_path,
        "auth_logout.py",
        (
            "def api_auth_logout_post():\n"
            "    with get_session() as db:\n"
            "        username, err = require_auth(db, lock_user=True)\n"
            "        if err:\n"
            "            db.rollback()\n"
            "            return err\n"
            "        backend.logout(db, username, tok, ref)\n"
        ),
    )
    _write_route(
        tmp_path,
        "users_me_password.py",
        (
            "def api_users_me_password_put():\n"
            "    with get_session() as session:\n"
            "        [username, auth_error] = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.change_password(session, old, new, username)\n"
        ),
    )
    _write_route(
        tmp_path,
        "users_me_email.py",
        (
            "def api_users_me_email_put():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.change_email(session, pwd, email, username)\n"
        ),
    )
    _write_route(
        tmp_path,
        "users_me.py",
        (
            "def api_users_me_get():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        return {}\n\n"
            "def api_users_me_delete():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.delete_user(session, pwd, username)\n"
        ),
    )
    _write_route(
        tmp_path,
        "articles.py",
        (
            "def api_articles_post():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        backend.add_article(session, username)\n"
        ),
    )

    assert collect_concurrency_findings(tmp_path) == []


def test_critical_routes_negative_missing_lock_and_rollback(tmp_path: Path) -> None:
    """Критичные роуты без lock_user=True или без корректного rollback отлавливаются."""
    _write_route(
        tmp_path,
        "auth_logout.py",
        (
            "def api_auth_logout_post():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.logout(session, username, tok, ref)\n"
        ),
    )
    _write_route(
        tmp_path,
        "users_me_password.py",
        (
            "def api_users_me_password_put():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=False)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        backend.change_password(session, old, new, username)\n"
        ),
    )
    _write_route(
        tmp_path,
        "auth_revoke_single.py",
        (
            "def api_auth_revoke_single():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "        revoke_refresh_token(session, tok)\n"
        ),
    )
    _write_route(
        tmp_path,
        "auth_revoke_access.py",
        (
            "def api_auth_revoke_access():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            return auth_error\n"
            "            session.rollback()\n"
            "        auth.revoke_access_token(session, tok)\n"
        ),
    )
    _write_route(
        tmp_path,
        "auth_unpacked.py",
        (
            "def api_auth_unpacked():\n"
            "    with get_session() as session:\n"
            "        res = require_auth(session, lock_user=True)\n"
            "        if res[1] is not None:\n"
            "            return res[1]\n"
            "        revoke_all_tokens(session, res[0])\n"
        ),
    )
    _write_route(
        tmp_path,
        "auth_nested_return.py",
        (
            "def api_auth_nested_return():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session, lock_user=True)\n"
            "        if auth_error is not None:\n"
            "            if flag:\n"
            "                return auth_error\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.delete_user(session, pwd, username)\n"
        ),
    )

    findings = collect_concurrency_findings(tmp_path)
    assert len(findings) == 7, findings
    assert any("auth_logout.py:3:" in f and "lock_user=True" in f for f in findings)
    assert any(
        "users_me_password.py:3:" in f and "lock_user=True" in f for f in findings
    )
    assert any("users_me_password.py:3:" in f and "rollback" in f for f in findings)
    assert any("auth_revoke_single.py:3:" in f and "rollback" in f for f in findings)
    assert any("auth_revoke_access.py:3:" in f and "rollback" in f for f in findings)
    assert any("auth_unpacked.py:3:" in f and "rollback" in f for f in findings)
    assert any("auth_nested_return.py:3:" in f and "rollback" in f for f in findings)


def test_backend_batch_relations_positive(tmp_path: Path) -> None:
    """Предварительный lock_user_and_targets до цикла связей не даёт нарушений."""
    _write_backend(
        tmp_path,
        (
            "def update_user_info(session, username, data):\n"
            "    list_value_updaters = {\n"
            "        'sub-users': user.sub_user,\n"
            "        'blocked-users': user.block_user,\n"
            "    }\n"
            "    targets = [t for k in ('sub-users',) for t in data.get(k, [])]\n"
            "    rows.lock_user_and_targets(session, username, targets)\n"
            "    for key, raw_value in data.items():\n"
            "        if key in list_value_updaters:\n"
            "            for value in raw_value:\n"
            "                list_value_updaters[key](session, username, value)\n\n"
            "def follow_single(session, username, target):\n"
            "    return user.sub_user(session, username, target)\n"
        ),
    )

    assert collect_concurrency_findings(tmp_path) == []


def test_backend_batch_relations_negative_bypasses(tmp_path: Path) -> None:
    """Отсутствие, условный, вложенный, comprehension и поздний lock отлавливаются."""
    _write_backend(
        tmp_path,
        (
            "def batch_missing_lock(session, username, targets):\n"
            "    for target in targets:\n"
            "        user.sub_user(session, username, target)\n\n"
            "def batch_lock_inside_loop(session, username, targets):\n"
            "    for target in targets:\n"
            "        rows.lock_user_and_targets(session, username, [target])\n"
            "        user.block_user(session, username, target)\n\n"
            "def batch_lock_after_loop(session, username, targets):\n"
            "    updaters: dict = {'sub-users': user.sub_user}\n"
            "    for target in targets:\n"
            "        updaters['sub-users'](session, username, target)\n"
            "    rows.lock_user_and_targets(session, username, targets)\n\n"
            "def batch_comprehension_no_lock(session, username, targets):\n"
            "    return [user.sub_user(session, username, t) for t in targets]\n\n"
            "def batch_conditional_lock(session, username, targets, cond):\n"
            "    if cond:\n"
            "        rows.lock_user_and_targets(session, username, targets)\n"
            "    for target in targets:\n"
            "        user.sub_user(session, username, target)\n\n"
            "def batch_two_loops_early_unprotected(session, username, targets):\n"
            "    for t in targets:\n"
            "        user.sub_user(session, username, t)\n"
            "    rows.lock_user_and_targets(session, username, targets)\n"
            "    for t in targets:\n"
            "        user.block_user(session, username, t)\n\n"
            "def outer_with_nested_batch(session, username, targets):\n"
            "    def _inner():\n"
            "        for t in targets:\n"
            "            user.sub_user(session, username, t)\n"
            "    return _inner()\n"
        ),
    )

    findings = collect_concurrency_findings(tmp_path)
    assert len(findings) == 7, findings
    expected = (
        "batch_missing_lock",
        "batch_lock_inside_loop",
        "batch_lock_after_loop",
        "batch_comprehension_no_lock",
        "batch_conditional_lock",
        "batch_two_loops_early_unprotected",
        "_inner",
    )
    for name in expected:
        assert any(name in f for f in findings), (name, findings)


def test_real_server_passes_concurrency_checks() -> None:
    """Реальный код server/ проходит все AST-проверки конкурентности."""
    assert collect_concurrency_findings() == []


def test_quality_gate_reports_db_concurrency_findings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """check_strict_tools включает нарушения конкурентности с тегом [db-concurrency]."""
    _write_route(
        tmp_path,
        "auth_logout.py",
        (
            "def api_auth_logout_post():\n"
            "    with get_session() as session:\n"
            "        username, auth_error = require_auth(session)\n"
            "        if auth_error is not None:\n"
            "            session.rollback()\n"
            "            return auth_error\n"
            "        backend.logout(session, username, tok, ref)\n"
        ),
    )
    monkeypatch.setattr(concurrency_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(
        quality_gate,
        "run_tool",
        lambda _args: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        ),
    )
    monkeypatch.setattr(quality_gate, "find_import_cycles", list)
    monkeypatch.setattr(quality_gate, "collect_missing_route_tests", list)
    monkeypatch.setattr(quality_gate, "collect_weak_test_findings", list)

    errors = quality_gate.check_strict_tools(sys.executable)
    assert len(errors) == 1, errors
    assert errors[0].startswith("[db-concurrency] src/api/routes/auth_logout.py:3:")


def test_weak_test_checks_detects_status_code_aliases(tmp_path: Path) -> None:
    """Алиасы `.status_code` и walrus ловятся в слабых assert, сброс имени — нет."""
    _write_test_file(
        tmp_path,
        "test_aliases.py",
        (
            "MOD_CODE = resp.status_code\n\n"
            "def test_in_alias():\n"
            "    code = resp.status_code\n"
            "    assert code in (200, 401)\n\n"
            "def test_subscript_alias():\n"
            "    refresh_code = results['refresh'].status_code\n"
            "    assert refresh_code in (200, 401)\n\n"
            "def test_annotated_alias():\n"
            "    code: int = resp.status_code\n"
            "    assert code in {200, 401}\n\n"
            "def test_chained_alias():\n"
            "    c1 = resp.status_code\n"
            "    c2 = c1\n"
            "    assert c2 in (200, 401)\n\n"
            "def test_or_alias():\n"
            "    code = resp.status_code\n"
            "    assert code == 200 or code == 401\n\n"
            "def test_mixed_or_alias():\n"
            "    code = resp.status_code\n"
            "    assert resp.status_code == 200 or code == 401\n\n"
            "def test_walrus_in_if():\n"
            "    if (code := resp.status_code):\n"
            "        assert code in (200, 401)\n\n"
            "def test_walrus_inline_assert():\n"
            "    assert (code := resp.status_code) in (200, 401)\n\n"
            "def test_unpack_alias():\n"
            "    code, body = resp.status_code, resp.json()\n"
            "    assert code in (200, 401)\n\n"
            "def test_ok_exact_alias():\n"
            "    code = resp.status_code\n"
            "    assert code == 200\n\n"
            "def test_ok_reassigned_name():\n"
            "    code = resp.status_code\n"
            "    assert code == 200\n"
            "    code = 'ok'\n"
            "    assert code in ('ok', 'done')\n\n"
            "def test_ok_nested_shadowing():\n"
            "    code = resp.status_code\n"
            "    def _check():\n"
            "        code = 'ok'\n"
            "        assert code in ('ok', 'done')\n"
            "    assert code == 200\n\n"
            "class TestSuite:\n"
            "    def test_module_alias_in_method(self):\n"
            "        assert MOD_CODE in (200, 401)\n"
        ),
    )

    findings = collect_weak_test_findings(tmp_path)
    expected_lines = (5, 9, 13, 18, 22, 26, 30, 33, 37, 58)
    assert len(findings) == len(expected_lines), findings
    for line_no in expected_lines:
        assert any(f"test_aliases.py:{line_no}:" in f for f in findings), (
            line_no,
            findings,
        )


def test_real_server_passes_weak_test_checks() -> None:
    """Реальные тесты server/ проходят усиленную проверку collect_weak_test_findings."""
    assert collect_weak_test_findings() == []
