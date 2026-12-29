"""
Unit-тесты для скриптов Quality Gate (`guard`, `quality_checks`, `cycle_check`,
`quality_gate`, `audit_prep`, `spec_guard`, `review_gate`, `test_approval`,
`check_coverage`).
Проверяют позитивные и негативные/граничные сценарии без моков внутренних слоёв.
Решения: `decisions/0033`, `decisions/0036`.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import audit_prep
import check_coverage
import cycle_check
from guard import (
    classify_test_category,
    find_guard_violations,
    is_existing_test_file,
    is_protected_file,
    is_protected_test_file,
)
import pytest
import protected_approval
import quality_checks
from quality_checks import (
    SUPPRESSION_PATTERNS,
    Finding,
    collect_suppression_findings,
)
import quality_gate
import review_gate
import spec_guard
import test_approval

_STRIPPED_GUARD_ENV = (
    "ALLOW_PROTECTED_CHANGES",
    "ALLOW_PROTECTED_PATHS",
    "ALLOW_TEST_CHANGES_PATHS",
)


def _git(root: Path, *args: str) -> None:
    """Выполняет `git <args>` в каталоге `root` с проверкой кода возврата."""
    subprocess.run(["git", *args], cwd=root, check=True)


def _clean_guard_env(**extra: str) -> dict[str, str]:
    """Возвращает окружение без env-флагов guard и с опциональными добавками."""
    env = {k: v for k, v in os.environ.items() if k not in _STRIPPED_GUARD_ENV}
    env.update(extra)
    return env


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Запускает подпроцесс с захватом вывода без исключения на ненулевом коде."""
    return subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True, check=False
    )


def _init_git_repo(root: Path) -> None:
    """Создаёт временный git-репозиторий с базовой структурой `server/`."""
    srv = root / "server"
    (srv / "quality").mkdir(parents=True)
    (srv / "app").mkdir()
    (srv / "tests" / "routes").mkdir(parents=True)
    (root / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (srv / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
    (srv / "app" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (srv / "tests" / "routes" / "test_demo.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    for args in (
        ("init", "-q"),
        ("config", "user.email", "t@t.com"),
        ("config", "user.name", "Tester"),
        ("config", "commit.gpgsign", "false"),
        ("add", "."),
        ("commit", "-q", "-m", "init"),
    ):
        _git(root, *args)


def _copy_guard_scripts(tmp_path: Path) -> Path:
    """Копирует актуальные скрипты guard во временный репозиторий и коммитит их."""
    for name in (
        "guard.py",
        "guard_checks.py",
        "guard_git.py",
        "protected_approval.py",
        "quality_checks.py",
        "spec_guard.py",
        "test_approval.py",
    ):
        src_file = quality_checks.SERVER_ROOT / "quality" / name
        (tmp_path / "server" / "quality" / name).write_text(
            src_file.read_text(encoding="utf-8"), encoding="utf-8"
        )
    _git(tmp_path, "add", "server/quality")
    _git(tmp_path, "commit", "-q", "-m", "add guard scripts")
    return tmp_path / "server" / "quality" / "guard.py"


def _commit_protected_approval(
    tmp_path: Path,
    slug: str,
    rel_paths: list[str],
    reason: str = "Согласованная правка конфига",
    *,
    base_ref: str | None = None,
) -> Path:
    """Создаёт `changes/<slug>/approved_protected.json` и коммитит его."""
    change_dir = tmp_path / "server" / "changes" / slug
    change_dir.mkdir(parents=True, exist_ok=True)
    proposal = change_dir / "proposal.md"
    if not proposal.exists():
        proposal.write_text(f"# {slug}\n", encoding="utf-8")
    manifest = protected_approval.approve_protected_changes(
        tmp_path, "server/", slug, rel_paths, reason, base_ref=base_ref
    )
    _git(tmp_path, "add", f"server/changes/{slug}")
    _git(tmp_path, "commit", "-q", "-m", f"approve protected for {slug}")
    return manifest


def _commit_test_approval(
    tmp_path: Path,
    slug: str,
    rel_paths: list[str],
    reason: str = "Изменение требований",
    *,
    base_ref: str | None = None,
) -> Path:
    """Создаёт `changes/<slug>/approved_tests.json` и коммитит от лица пользователя."""
    change_dir = tmp_path / "server" / "changes" / slug
    change_dir.mkdir(parents=True, exist_ok=True)
    proposal = change_dir / "proposal.md"
    if not proposal.exists():
        proposal.write_text(f"# {slug}\n", encoding="utf-8")
    manifest = test_approval.approve_test_changes(
        tmp_path, "server/", slug, rel_paths, reason, base_ref=base_ref
    )
    _git(tmp_path, "add", f"server/changes/{slug}")
    _git(tmp_path, "commit", "-q", "-m", f"approve tests for {slug}")
    return manifest


def _create_demo_change(
    root: Path,
    slug: str = "0999-demo",
    *,
    spec_required: bool = True,
    with_spec: bool = True,
    with_design: bool = False,
) -> Path:
    """Создаёт тестовую папку задачи в `server/changes/<slug>/`."""
    change_dir = root / "server" / "changes" / slug
    change_dir.mkdir(parents=True, exist_ok=True)
    flag = "true" if spec_required else "false"
    (change_dir / "proposal.md").write_text(
        f"---\nid: 0999\nspec_required: {flag}\n---\n\n# Demo\n\n- [ ] AC-01. Check.\n",
        encoding="utf-8",
    )
    if with_spec:
        (change_dir / "spec.md").write_text(
            "# Spec\n\n### REQ-SYS-999. Demo\n", encoding="utf-8"
        )
    if with_design:
        (change_dir / "design.md").write_text("# Design\n", encoding="utf-8")
    (change_dir / "tasks.md").write_text("- [ ] Step 1\n", encoding="utf-8")
    return change_dir


def test_guard_allows_new_src_appending_and_staged_new_test(tmp_path: Path) -> None:
    """Guard пропускает новый модуль в app/, дописывание и staged новый тест."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / "app" / "new_mod.py").write_text("y = 2\n", encoding="utf-8")
    demo = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo.write_text(
        demo.read_text(encoding="utf-8")
        + "\ndef test_second() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    new_test = tmp_path / "server" / "tests" / "routes" / "test_brand_new.py"
    new_test.write_text("def test_one() -> None:\n    assert True\n", encoding="utf-8")
    _git(tmp_path, "add", "server/tests/routes/test_brand_new.py")
    new_test.write_text(
        "def test_one() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_guard_blocks_staged_only_index_bypass_new_conftest_and_skips(
    tmp_path: Path,
) -> None:
    """Staged-правка с откатом WT, новый conftest.py, skip и удаление блокируются."""
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    (srv / "pyproject.toml").write_text(
        "[tool.ruff]\nline-length = 120\n", encoding="utf-8"
    )
    _git(tmp_path, "add", "server/pyproject.toml")
    _git(tmp_path, "checkout", "--", "server/pyproject.toml")
    (srv / "tests" / "routes" / "conftest.py").write_text(
        "import pytest\n", encoding="utf-8"
    )
    demo = srv / "tests" / "routes" / "test_demo.py"
    demo.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert False\n",
        encoding="utf-8",
    )
    (srv / "tests" / "routes" / "test_new_skip.py").write_text(
        "import pytest\npytest.importorskip('foo')\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    for needle in (
        "pyproject.toml",
        "tests/routes/conftest.py",
        "skip/xfail",
        "test_new_skip.py",
        "изменена или удалена строка защищённого теста",
    ):
        assert any(needle in v for v in violations), (needle, violations)

    demo.unlink()
    violations_base = find_guard_violations(tmp_path, "server/", "HEAD")
    assert any("Удалён защищённый тест" in v for v in violations_base)


def test_guard_cli_override_flags(tmp_path: Path) -> None:
    """Проверяет fail-closed отказ от старых env/CLI обходов и работу manifest."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    guard_copy = _copy_guard_scripts(tmp_path)
    _git(tmp_path, "checkout", "-q", "-b", "change-0900-cfg")
    (tmp_path / "server" / "pyproject.toml").write_text("x = 1\n", encoding="utf-8")

    clean_env = _clean_guard_env()
    blocked = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert blocked.returncode == 1
    assert "approve-protected" in blocked.stderr

    for env_override in (
        {"ALLOW_PROTECTED_CHANGES": "1"},
        {"ALLOW_PROTECTED_PATHS": "server/pyproject.toml"},
    ):
        old_rejected = _run_cmd(
            [sys.executable, str(guard_copy)],
            env=_clean_guard_env(**env_override),
        )
        assert old_rejected.returncode == 1
        assert "approve-protected" in old_rejected.stderr

    for cli_val in ("pyproject.toml", ""):
        cli_rejected = _run_cmd(
            [sys.executable, str(guard_copy), "--allow-protected-path", cli_val],
            env=clean_env,
        )
        assert cli_rejected.returncode == 1
        assert "approve-protected" in cli_rejected.stderr

    _commit_protected_approval(
        tmp_path,
        "0900-cfg",
        ["pyproject.toml"],
        reason="Обновление настроек ruff",
    )
    ok_proc = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert ok_proc.returncode == 0, ok_proc.stderr


def test_guard_path_classifiers() -> None:
    """Проверяет классификаторы защищённых путей и тестовых файлов."""
    for p in ("pyproject.toml", "quality/guard.py", "tests/routes/conftest.py"):
        assert is_protected_file(p), p
    assert not is_protected_file("app/backend.py")
    assert is_existing_test_file("tests/routes/test_users.py")
    assert is_existing_test_file("app/db/tests/test_user.py")
    assert not is_existing_test_file("app/db/user.py")


def test_suppression_patterns_and_tokenizer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Детектор подавлений ловит flake8/mypy-директивы, но игнорирует строки."""
    for sample in (
        "# flake8: noqa",
        "# ruff: noqa: E501",
        '# mypy: disable-error-code="assignment"',
        "# mypy: disallow-untyped-defs=False",
        "# type: ignore[arg-type]",
    ):
        assert any(pat.search(sample) for _, pat in SUPPRESSION_PATTERNS), sample

    src_dir = tmp_path / "app"
    src_dir.mkdir()
    (tmp_path / "start.py").write_text('s = "# noqa"\n', encoding="utf-8")
    (src_dir / "mod.py").write_text(
        "# mypy: disallow-untyped-defs=False\nx = 1\n", encoding="utf-8"
    )
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    findings = collect_suppression_findings()
    assert len(findings) == 1
    assert findings[0].file == "app/mod.py"
    assert findings[0].code == "mypy-ignore"


def test_cycle_detection_under_tests_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверка циклов работает, даже если путь содержит папку `tests`."""
    repo_root = tmp_path / "tests" / "repo" / "server"
    src_pkg = repo_root / "app" / "pkg"
    src_pkg.mkdir(parents=True)
    (repo_root / "start.py").write_text("x = 1\n", encoding="utf-8")
    (repo_root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "a.py").write_text("from . import b\n", encoding="utf-8")
    (src_pkg / "b.py").write_text("from app.pkg import a\n", encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", repo_root)
    cycles = cycle_check.find_import_cycles()
    assert any("app.pkg.a" in c and "app.pkg.b" in c for c in cycles)


def test_quality_gate_zero_tolerance(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Quality Gate падает при любой находке и возвращает 0 при чистом прогоне."""
    for name, fn in (
        ("check_strict_tools", lambda _py: []),
        ("collect_ruff_findings", lambda _py: []),
        ("collect_mypy_findings", lambda _py: []),
        ("collect_vulture_findings", lambda _py: []),
        ("collect_suppression_findings", list),
    ):
        monkeypatch.setattr(quality_gate, name, fn)

    assert quality_gate.main() == 0
    assert "QUALITY GATE PASSED" in capsys.readouterr().out

    monkeypatch.setattr(
        quality_gate,
        "collect_ruff_findings",
        lambda _py: [Finding("app/a.py", "F401", "app/a.py:1 [F401] unused")],
    )
    assert quality_gate.main() == 1
    err = capsys.readouterr().err
    assert "QUALITY GATE FAILED" in err
    assert "[ruff] app/a.py:1 [F401] unused" in err


def test_guard_blocks_diff_suppressions_and_arch_invariants(tmp_path: Path) -> None:
    """Guard блокирует новые директивы подавления в diff и правки ARCH_INVARIANTS.md."""
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    (srv / "ARCH_INVARIANTS.md").write_text("# rules\n", encoding="utf-8")
    _git(tmp_path, "add", "server/ARCH_INVARIANTS.md")
    _git(tmp_path, "commit", "-q", "-m", "add arch invariants")

    (srv / "ARCH_INVARIANTS.md").write_text("# modified\n", encoding="utf-8")
    (srv / "app" / "app.py").write_text(
        "x = 1  # noqa: F401\ny = 2  # type: ignore[arg-type]\n", encoding="utf-8"
    )
    (srv / "app" / "new_sup.py").write_text(
        "z = 3  # pylint: disable=unused-variable\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("ARCH_INVARIANTS.md" in v for v in violations)
    assert any("noqa" in v and "app/app.py" in v for v in violations)
    assert any("type-ignore" in v and "app/app.py" in v for v in violations)
    assert any("pylint-disable" in v and "app/new_sup.py" in v for v in violations)


def test_guard_blocks_mock_theater_and_bypass_variants(tmp_path: Path) -> None:
    """Блокируются внутренние моки, обходы patch/relative/staged и внешние моки."""
    _init_git_repo(tmp_path)
    tests_dir = tmp_path / "server" / "tests" / "routes"
    unit_dir = tmp_path / "server" / "app" / "db" / "tests"
    unit_dir.mkdir(parents=True)

    (tests_dir / "test_internal_mock.py").write_text(
        "from unittest.mock import patch\n"
        "def test_bad() -> None:\n"
        "    # external-api-mock: попытка обойти запрет\n"
        "    with patch('app.db.user.get_user'):\n"
        "        assert True\n",
        encoding="utf-8",
    )
    (tests_dir / "test_unmarked_ext.py").write_text(
        "from unittest.mock import patch\n"
        "def test_ext_bad() -> None:\n"
        "    with patch('requests.get'):\n        assert True\n",
        encoding="utf-8",
    )
    (tests_dir / "test_valid_ext.py").write_text(
        "from unittest.mock import patch\n"
        "def test_ext_ok(tmp_path, monkeypatch) -> None:\n"
        "    monkeypatch.chdir(tmp_path)\n"
        "    # external-api-mock: внешний платёжный шлюз\n"
        "    with patch('requests.post'):\n        assert True\n",
        encoding="utf-8",
    )
    (tests_dir / "test_bypass_variants.py").write_text(
        "import unittest.mock\nfrom unittest.mock import patch as p\n"
        "from app.api import shared\n"
        "def test_variants(monkeypatch) -> None:\n"
        "    # external-api-mock: обход 1\n"
        "    with unittest.mock.patch.object(shared, 'x'): pass\n"
        "    # external-api-mock: обход 2\n"
        "    with p(target='app.backend.fn'): pass\n"
        "    # external-api-mock: обход 3\n"
        "    monkeypatch.setattr(shared.app.config, 'DEBUG', True)\n",
        encoding="utf-8",
    )
    (unit_dir / "test_rel.py").write_text(
        "from unittest.mock import patch\nfrom .. import user\n"
        "def test_rel() -> None:\n"
        "    # external-api-mock: обход через относительный импорт\n"
        "    with patch.multiple(user, x=1):\n        assert True\n",
        encoding="utf-8",
    )
    staged_test = tests_dir / "test_staged_bad.py"
    staged_test.write_text(
        "from unittest.mock import patch\n"
        "def test_bad() -> None:\n"
        "    with patch('requests.get'):  # noqa: F401\n        assert True\n",
        encoding="utf-8",
    )
    _git(tmp_path, "add", "server/tests/routes/test_staged_bad.py")
    staged_test.write_text(
        "def test_bad() -> None:\n    assert True\n", encoding="utf-8"
    )
    (tests_dir / "test_http_patch.py").write_text(
        "import requests\ndef test_ok() -> None:\n"
        "    requests.patch('http://127.0.0.1:5000/users/me', json={}, timeout=10)\n",
        encoding="utf-8",
    )
    (tests_dir / "test_mock_patch.py").write_text(
        "import unittest.mock\nimport unittest.mock as um\nimport unittest as u\n"
        "from unittest import mock\nfrom unittest import mock as um_alias\n"
        "import mock as m_alias\n"
        "def test_bad(mocker) -> None:\n"
        "    unittest.mock.patch('app.db.user.get_user')\n"
        "    um.patch('requests.get')\n"
        "    u.mock.patch('app.db.user.get_user')\n"
        "    mock.patch('requests.post')\n"
        "    um_alias.patch('requests.get')\n"
        "    m_alias.patch('requests.put')\n"
        "    mocker.patch('requests.delete')\n",
        encoding="utf-8",
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("test_internal_mock.py" in v for v in violations)
    assert any("test_unmarked_ext.py" in v for v in violations)
    assert not any("test_valid_ext.py" in v for v in violations)
    assert not any("test_http_patch.py" in v for v in violations)
    assert len([v for v in violations if "test_bypass_variants.py" in v]) == 3
    assert len([v for v in violations if "test_mock_patch.py" in v]) == 7
    assert any("test_rel.py" in v for v in violations)
    assert any(
        "test_staged_bad.py" in v and "Немаркированный мок" in v for v in violations
    )
    assert any("test_staged_bad.py" in v and "noqa" in v for v in violations)


def test_guard_directory_boundaries(tmp_path: Path) -> None:
    """Разрешены server/ и decisions/; корневой issues/ и client/ запрещены."""
    _init_git_repo(tmp_path)
    for rel, content in (
        ("decisions/0001.md", "# ADR\n"),
        ("server/changes/0001-demo/proposal.md", "# Server change\n"),
        ("server/docs/REJECT_LOG.md", "# Log\n"),
        ("issues/0002.md", "# Root issue\n"),
        ("client/app.ts", "const x = 1;\n"),
    ):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add dirs")

    (tmp_path / "decisions/0001.md").write_text("# ADR updated\n", encoding="utf-8")
    (tmp_path / "server/changes/0001-demo/proposal.md").write_text(
        "# Server change updated\n", encoding="utf-8"
    )
    (tmp_path / "server/docs/REJECT_LOG.md").write_text(
        "# Log updated\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    (tmp_path / "issues/0002.md").write_text("# Root issue updated\n", encoding="utf-8")
    assert any(
        "issues/0002.md" in v for v in find_guard_violations(tmp_path, "server/", None)
    )
    (tmp_path / "client/app.ts").write_text("const x = 2;\n", encoding="utf-8")
    assert any(
        "client/app.ts" in v for v in find_guard_violations(tmp_path, "server/", None)
    )


def test_collect_missing_route_tests_detects_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет выявление api_<method>_<type> без парного test_<method>_<type>."""
    routes_dir = tmp_path / "app" / "api" / "routes"
    e2e_dir = tmp_path / "tests" / "spec" / "routes"
    routes_dir.mkdir(parents=True)
    e2e_dir.mkdir(parents=True)
    (routes_dir / "demo.py").write_text(
        "def api_demo_get() -> None:\n    pass\n"
        "def api_demo_post() -> None:\n    pass\n",
        encoding="utf-8",
    )
    (e2e_dir / "test_demo.py").write_text(
        "def test_demo_get() -> None:\n    pass\n", encoding="utf-8"
    )
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    assert quality_checks.collect_missing_route_tests() == [
        "app/api/routes/demo.py: api_demo_post -> "
        "нет test_demo_post в tests/spec/routes/test_demo.py"
    ]


def test_audit_prep_snapshot_duplicates_and_ruff_error_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет генерацию audit_snapshot, дубли без докстрингов, ADR и сбой ruff."""
    for d in ("app", "tests", "quality", "decisions", "deployment"):
        (tmp_path / d).mkdir()
    (tmp_path / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "deployment" / "requirements.txt").write_text(
        "Flask\nunused_fake_pkg\n", encoding="utf-8"
    )
    (tmp_path / "decisions" / "0001-demo.md").write_text(
        "title: Demo\nstatus: accepted\n", encoding="utf-8"
    )
    (tmp_path / "app" / "dups.py").write_text(
        "import flask\n"
        "def fn_a(x: int) -> int:\n"
        '    """Первый докстринг."""\n'
        "    a = x + 1\n    b = a + 2\n    c = b + 3\n    d = c + 4\n    return d\n"
        "def fn_b(y: int) -> int:\n"
        '    """Совсем другой докстринг."""\n'
        "    p = y + 1\n    q = p + 2\n    r = q + 3\n    s = r + 4\n    return s\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)

    snap = audit_prep.build_audit_snapshot(sys.executable)
    assert "C901 > 15" in snap
    assert "REJECT_LOG" not in snap and "300 / 400" not in snap
    assert "Дубль AST" in snap and "fn_a" in snap and "fn_b" in snap
    assert "`unused_fake_pkg` не найден в импортах" in snap
    assert "`0001-demo.md` | Demo | accepted" in snap

    monkeypatch.setattr(
        audit_prep,
        "run_tool",
        lambda args: subprocess.CompletedProcess(args, 2, "", "boom"),
    )
    with pytest.raises(RuntimeError, match="ruff C901 failed"):
        audit_prep._collect_c901_functions(sys.executable)


def test_guard_granular_allowlist_does_not_bypass_tests_or_suppressions(
    tmp_path: Path,
) -> None:
    """`approved_protected.json` не отключает тесты, skip, подавления и границы."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    srv = tmp_path / "server"
    (srv / "Makefile").write_text("help:\n\t@echo ok\n", encoding="utf-8")
    _git(tmp_path, "add", "server/Makefile")
    _git(tmp_path, "commit", "-q", "-m", "add makefile")

    guard_copy = _copy_guard_scripts(tmp_path)
    _git(tmp_path, "checkout", "-q", "-b", "change-0905-makefile")
    _commit_protected_approval(
        tmp_path, "0905-makefile", ["Makefile"], reason="Новая цель Makefile"
    )
    env = _clean_guard_env()
    (srv / "Makefile").write_text("help:\n\t@echo changed\n", encoding="utf-8")
    assert _run_cmd([sys.executable, str(guard_copy)], env=env).returncode == 0

    # 1. Правка старого теста -> блок.
    demo_test = srv / "tests" / "routes" / "test_demo.py"
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 2\n", encoding="utf-8"
    )
    proc = _run_cmd([sys.executable, str(guard_copy)], env=env)
    assert proc.returncode == 1 and "test_demo.py" in proc.stderr

    # 2. skip/xfail в новом тесте -> блок.
    _git(tmp_path, "checkout", "--", "server/tests/routes/test_demo.py")
    skip_test = srv / "tests" / "routes" / "test_skip_blocked.py"
    skip_test.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_s() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    proc = _run_cmd([sys.executable, str(guard_copy)], env=env)
    assert proc.returncode == 1 and "skip/xfail" in proc.stderr
    skip_test.unlink()

    # 3. Директива подавления ruff в app/ -> блок.
    (srv / "app" / "app.py").write_text("x = 1  # noqa: F401\n", encoding="utf-8")
    proc = _run_cmd([sys.executable, str(guard_copy)], env=env)
    assert proc.returncode == 1 and "noqa" in proc.stderr

    # 4. Файл в client/ -> блок.
    _git(tmp_path, "checkout", "--", "server/app/app.py")
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "x.js").write_text("console.log(1);\n", encoding="utf-8")
    proc = _run_cmd([sys.executable, str(guard_copy)], env=env)
    assert proc.returncode == 1 and "client/x.js" in proc.stderr

    # 5. Внутренний мок в новом тесте -> блок.
    (tmp_path / "client" / "x.js").unlink()
    (srv / "tests" / "routes" / "test_mock.py").write_text(
        "from unittest.mock import patch\ndef test_m() -> None:\n"
        "    # external-api-mock: попытка обойти\n"
        "    with patch('app.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    proc = _run_cmd([sys.executable, str(guard_copy)], env=env)
    assert proc.returncode == 1 and "app.db.user.get_user" in proc.stderr


def test_guard_allow_test_changes_blocks_skips_and_configs(tmp_path: Path) -> None:
    """approved_tests.json разрешает правку теста, но блокирует skip/конфиги;
    старый env ALLOW_TEST_CHANGES_PATHS отклонён.
    """
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    guard_copy = _copy_guard_scripts(tmp_path)
    _git(tmp_path, "checkout", "-q", "-b", "change-0901-demo")
    clean_env = _clean_guard_env()

    legacy = _run_cmd(
        [sys.executable, str(guard_copy)],
        env=_clean_guard_env(
            ALLOW_TEST_CHANGES_PATHS="server/tests/routes/test_demo.py"
        ),
    )
    assert legacy.returncode == 1 and "approve-test-change" in legacy.stderr

    _commit_test_approval(
        tmp_path,
        "0901-demo",
        ["tests/routes/test_demo.py"],
        reason="Обновление контракта",
    )
    demo_test = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8"
    )
    ok_proc = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert ok_proc.returncode == 0, ok_proc.stderr

    demo_test.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    skip_proc = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert skip_proc.returncode == 1 and "skip/xfail" in skip_proc.stderr

    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8"
    )
    (tmp_path / "server" / "pyproject.toml").write_text("x = 2\n", encoding="utf-8")
    cfg_proc = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert cfg_proc.returncode == 1 and "pyproject.toml" in cfg_proc.stderr


def test_guard_merge_base_and_change_folder_removal(tmp_path: Path) -> None:
    """На feature-ветке промежуточные коммиты ловятся через merge-base;
    удаление закрытой папки в server/changes/ разрешено.
    """
    _init_git_repo(tmp_path)
    change_dir = tmp_path / "server" / "changes" / "0001-demo"
    change_dir.mkdir(parents=True)
    (change_dir / "proposal.md").write_text("# Demo\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add change")
    _git(tmp_path, "branch", "-M", "main")
    _git(tmp_path, "checkout", "-q", "-b", "issue-999-test")

    _git(tmp_path, "rm", "-rq", "server/changes/0001-demo")
    assert find_guard_violations(tmp_path, "server/", None) == []
    _git(tmp_path, "commit", "-q", "-m", "close change")

    (tmp_path / "server" / "pyproject.toml").write_text("x = 99\n", encoding="utf-8")
    (tmp_path / "server" / "tests" / "routes" / "test_demo.py").write_text(
        "def test_ok() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    (tmp_path / "server" / "app" / "app.py").write_text(
        "x = 1  # noqa: F401\n", encoding="utf-8"
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "bad intermediate")

    (tmp_path / "server" / "app" / "clean.py").write_text("y = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "server/app/clean.py")
    _git(tmp_path, "commit", "-q", "-m", "clean second")

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("pyproject.toml" in v for v in violations)
    assert any("test_demo.py" in v for v in violations)
    assert any("noqa" in v for v in violations)


def test_guard_dot_paths_and_rename_bypass(tmp_path: Path) -> None:
    """Dot-пути и rename теста с skip/моком проверяются корректно."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add gitignore")
    guard_copy = _copy_guard_scripts(tmp_path)
    clean_env = _clean_guard_env()

    _git(tmp_path, "branch", "-M", "main")
    _git(tmp_path, "checkout", "-q", "-b", "change-0902-rename")
    _commit_protected_approval(
        tmp_path, "0902-rename", [".gitignore"], reason="Обновление .gitignore"
    )
    (tmp_path / "server" / ".gitignore").write_text(
        "__pycache__/\n*.log\n", encoding="utf-8"
    )
    assert _run_cmd([sys.executable, str(guard_copy)], env=clean_env).returncode == 0
    _git(tmp_path, "checkout", "--", "server/.gitignore")

    _commit_test_approval(
        tmp_path, "0902-rename", ["tests/routes/test_demo.py"], reason="Переименование"
    )
    _git(
        tmp_path,
        "mv",
        "server/tests/routes/test_demo.py",
        "server/tests/routes/test_renamed.py",
    )
    (tmp_path / "server" / "tests" / "routes" / "test_renamed.py").write_text(
        "import pytest\nfrom unittest.mock import patch\n"
        "@pytest.mark.skip\ndef test_ok() -> None:\n"
        "    with patch('app.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    ren_proc = _run_cmd([sys.executable, str(guard_copy)], env=clean_env)
    assert ren_proc.returncode == 1
    assert "skip/xfail" in ren_proc.stderr
    assert "app.db.user.get_user" in ren_proc.stderr


def test_openapi_spec_is_independent_of_hash_seed() -> None:
    """Проверяет побайтовый детерминизм openapi.json при разных PYTHONHASHSEED."""
    importlib.import_module("app.api.api")
    from app.api import openapi

    expected = openapi.render_openapi_json()
    server_root = quality_checks.SERVER_ROOT
    script = (
        "import importlib; importlib.import_module('app.api.api'); "
        "from app.api import openapi; "
        "from app.api.registry import RouteContract; "
        "from app.request_status import ErrorType; "
        "c1 = RouteContract(path='/d1', method='POST', operation_id='d1', "
        "summary='D', tag='D', auth='required', "
        "error_types=(ErrorType.InvalidToken, ErrorType.InvalidCredentials)); "
        "c2 = RouteContract(path='/d2', method='POST', operation_id='d2', "
        "summary='D', tag='D', auth='required', "
        "error_types=(ErrorType.InvalidCredentials, ErrorType.InvalidToken)); "
        "r1 = openapi._build_error_responses(c1); "
        "r2 = openapi._build_error_responses(c2); "
        "assert r1 == r2, (r1, r2); "
        "assert r1['401']['description'] == "
        "'Invalid credentials, Missing or invalid token', r1; "
        "print(openapi.render_openapi_json(), end='')"
    )
    for seed in ("0", "1", "42"):
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=server_root,
            env=dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=str(server_root)),
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout == expected, f"Расхождение при PYTHONHASHSEED={seed}"


def test_guard_checks_all_test_helper_modules(tmp_path: Path) -> None:
    """Guard проверяет все .py в tests/ и app/**/tests/ на моки, skip и правки."""
    for p in (
        "tests/spec/routes/utils.py",
        "tests/spec/routes/sub/helper.py",
        "app/db/tests/helpers.py",
        "app/tests/sub/utils.py",
        "app/conftest.py",
        "app/db/conftest.py",
        "quality/tests/test_quality_scripts.py",
    ):
        assert is_existing_test_file(p), p
    for p in (
        "app/tests_utils.py",
        "tests_extra/utils.py",
        "tests/README.md",
        "quality/guard.py",
    ):
        assert not is_existing_test_file(p), p

    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    srv = tmp_path / "server"

    bad_helper = srv / "tests" / "routes" / "utils.py"
    bad_helper.write_text(
        'from unittest.mock import patch\npatch("app.db.user.get_user")\n',
        encoding="utf-8",
    )
    assert any(
        "tests/routes/utils.py" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )

    unit_helper = srv / "app" / "db" / "tests" / "helpers.py"
    unit_helper.parent.mkdir(parents=True, exist_ok=True)
    unit_helper.write_text('import pytest\npytest.skip("nope")\n', encoding="utf-8")
    v_skip = find_guard_violations(tmp_path, "server/", None)
    assert any("app/db/tests/helpers.py" in v and "skip/xfail" in v for v in v_skip)

    bad_helper.unlink()
    unit_helper.unlink()

    clean_helper = srv / "tests" / "routes" / "clean_utils.py"
    clean_helper.write_text(
        'def make_name() -> str:\n    return "ok"\n', encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    _git(tmp_path, "add", "server/tests/routes/clean_utils.py")
    _git(tmp_path, "commit", "-q", "-m", "add clean helper")
    _git(tmp_path, "checkout", "-q", "-b", "change-0903-helper")
    clean_helper.write_text(
        'def make_name() -> str:\n    return "changed"\n', encoding="utf-8"
    )
    v_edit = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "изменена или удалена строка защищённого теста" in v
        and "tests/routes/clean_utils.py" in v
        for v in v_edit
    )

    _commit_test_approval(
        tmp_path, "0903-helper", ["tests/routes/clean_utils.py"], reason="Обновление"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_src_conftest_excluded_from_prod_checks_and_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """app/conftest.py исключён из прод-проверок, но не из подавлений."""
    src_dir = tmp_path / "app"
    src_dir.mkdir(parents=True)
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "mod.py").write_text("from app import conftest\n", encoding="utf-8")
    conftest_path = src_dir / "conftest.py"
    conftest_path.write_text("from app import mod\nx = 1  # noqa\n", encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", tmp_path)

    assert conftest_path not in quality_checks.iter_source_files(include_tests=False)
    assert conftest_path in quality_checks.iter_source_files(include_tests=True)
    assert cycle_check.find_import_cycles() == []
    assert any(f.file == "app/conftest.py" for f in collect_suppression_findings())


def test_collect_mypy_and_vulture_targets_and_e2e_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`mypy` проверяет `quality` отдельно и ловит ошибки в `tests/`; `vulture` ок."""
    calls: list[list[str]] = []

    def fake_run_tool(args: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[-1] == "quality":
            return subprocess.CompletedProcess(
                args=args,
                returncode=1,
                stdout=(
                    "quality/audit_prep.py:10: error: Incompatible types [assignment]\n"
                    "Found 1 error in 1 file (checked 5 source files)\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout="", stderr=""
        )

    monkeypatch.setattr(quality_checks, "run_tool", fake_run_tool)
    findings = quality_checks.collect_mypy_findings(sys.executable)
    assert [call[3:] for call in calls] == [
        ["app", "start.py", "tests", "deployment/scoped_env.py"],
        ["quality"],
    ]
    assert findings == [
        Finding(
            "quality/audit_prep.py",
            "assignment",
            "quality/audit_prep.py:10 [assignment] Incompatible types",
        )
    ]

    calls.clear()
    assert quality_checks.collect_vulture_findings(sys.executable) == []
    assert len(calls) == 1 and calls[0][:3] == [sys.executable, "-m", "vulture"]
    targets = calls[0][3:]
    assert targets.count("quality/vulture_whitelist.py") == 1
    assert "start.py" in targets and "deployment/scoped_env.py" in targets
    assert any(p.startswith("app/") for p in targets)
    assert any(p.startswith("quality/") for p in targets)
    assert all(
        "tests" not in Path(p).parts and Path(p).name != "conftest.py" for p in targets
    )

    # Реальный mypy через Quality Gate на e2e-ошибке.
    monkeypatch.undo()
    (tmp_path / "pyproject.toml").write_text(
        '[tool.mypy]\npython_version = "3.12"\nstrict = true\n'
        "disallow_any_explicit = true\nexplicit_package_bases = true\n"
        'namespace_packages = true\nmypy_path = "quality"\nshow_error_codes = true\n',
        encoding="utf-8",
    )
    for rel, body in (
        ("app/__init__.py", ""),
        ("start.py", "VALUE: int = 1\n"),
        ("quality/__init__.py", ""),
        (
            "tests/routes/test_sample.py",
            "def test_sample(untyped_fixture) -> None:\n    assert untyped_fixture\n",
        ),
    ):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_gate, "check_strict_tools", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_ruff_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_vulture_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_suppression_findings", list)

    assert quality_gate.main() == 1
    assert (
        "[mypy] tests/routes/test_sample.py:1 [no-untyped-def]"
        in capsys.readouterr().err
    )

    (tmp_path / "tests/routes/test_sample.py").write_text(
        "def test_sample(typed_fixture: int) -> None:\n    assert typed_fixture == 1\n",
        encoding="utf-8",
    )
    assert quality_gate.main() == 0
    assert "QUALITY GATE PASSED" in capsys.readouterr().out


@pytest.mark.parametrize(
    "form_name,snippet",
    [
        ("single_skip", "pytestmark = pytest.mark.skip\n"),
        ("single_skipif", 'pytestmark = pytest.mark.skipif(True, reason="blocked")\n'),
        ("single_xfail", 'pytestmark = pytest.mark.xfail(reason="broken")\n'),
        ("list_skip", "pytestmark = [pytest.mark.slow, pytest.mark.skip]\n"),
        (
            "list_skipif",
            'pytestmark = [pytest.mark.skipif(True, reason="blocked")]\n',
        ),
        (
            "multiline_list_xfail",
            "pytestmark = [\n    pytest.mark.slow,\n"
            '    pytest.mark.xfail(reason="broken"),\n]\n',
        ),
    ],
)
def test_guard_blocks_module_pytestmark_skips_in_all_test_dirs(
    tmp_path: Path, form_name: str, snippet: str
) -> None:
    """Модульные skip/skipif/xfail блокируются в новом файле, индексе и существующем."""
    _init_git_repo(tmp_path)
    test_dirs = ("tests/routes", "app/tests", "app/db/tests")
    existing_rels: list[str] = []
    for rel_dir in test_dirs:
        (tmp_path / "server" / rel_dir).mkdir(parents=True, exist_ok=True)
        existing_rel = f"{rel_dir}/test_existing_{form_name}.py"
        (tmp_path / "server" / existing_rel).write_text(
            "import pytest\ndef test_ok() -> None:\n    assert True\n", encoding="utf-8"
        )
        existing_rels.append(existing_rel)
    _git(tmp_path, "add", *[f"server/{r}" for r in existing_rels])
    _git(tmp_path, "commit", "-q", "-m", "add existing tests")

    for rel_dir, existing_rel in zip(test_dirs, existing_rels, strict=True):
        existing_file = tmp_path / "server" / existing_rel

        untracked_rel = f"{rel_dir}/test_new_{form_name}.py"
        untracked_file = tmp_path / "server" / untracked_rel
        untracked_file.write_text(
            f"import pytest\n{snippet}def test_case() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        assert any(
            "skip/xfail" in v and untracked_rel in v
            for v in find_guard_violations(tmp_path, "server/", None)
        )
        untracked_file.unlink()

        staged_rel = f"{rel_dir}/test_staged_{form_name}.py"
        staged_file = tmp_path / "server" / staged_rel
        staged_file.write_text(
            f"import pytest\n{snippet}def test_case() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        _git(tmp_path, "add", f"server/{staged_rel}")
        staged_file.write_text(
            "def test_case() -> None:\n    assert True\n", encoding="utf-8"
        )
        assert any(
            "skip/xfail" in v and staged_rel in v
            for v in find_guard_violations(tmp_path, "server/", None)
        )
        _git(tmp_path, "rm", "-qf", f"server/{staged_rel}")

        existing_file.write_text(
            f"import pytest\n{snippet}def test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        assert any(
            "skip/xfail" in v and existing_rel in v
            for v in find_guard_violations(tmp_path, "server/", None)
        )
        _git(tmp_path, "add", f"server/{existing_rel}")
        _git(tmp_path, "checkout", "--", f"server/{existing_rel}")
        assert any(
            "skip/xfail" in v and existing_rel in v
            for v in find_guard_violations(tmp_path, "server/", None)
        )
        _git(tmp_path, "reset", "-q", "HEAD", "--", f"server/{existing_rel}")


@pytest.mark.parametrize("rel_dir", ["tests/spec/routes", "app/tests", "app/db/tests"])
def test_guard_allows_regular_pytestmark_and_keeps_decorator_checks(
    tmp_path: Path, rel_dir: str
) -> None:
    """Обычные маркеры и параметризация проходят, а декораторы/вызовы блокируются."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    (tmp_path / "server" / rel_dir).mkdir(parents=True, exist_ok=True)
    existing_rel = f"{rel_dir}/test_allowed_existing.py"
    existing_file = tmp_path / "server" / existing_rel
    existing_file.write_text(
        "import pytest\ndef test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    _git(tmp_path, "add", f"server/{existing_rel}")
    _git(tmp_path, "commit", "-q", "-m", "add clean test")
    _git(tmp_path, "checkout", "-q", "-b", "change-0904-marks")
    if is_protected_test_file(existing_rel):
        _commit_test_approval(
            tmp_path, "0904-marks", [existing_rel], reason="Проверка обычных маркеров"
        )

    clean_body = (
        "import pytest\npytestmark = [\n    pytest.mark.slow,\n"
        '    pytest.mark.usefixtures("db"),\n    pytest.mark.skipped,\n]\n'
        '@pytest.mark.parametrize("value", [1, 2])\n'
        "def test_ok(value: int) -> None:\n    assert value > 0\n"
    )
    (tmp_path / "server" / f"{rel_dir}/test_clean_new.py").write_text(
        clean_body, encoding="utf-8"
    )
    staged_rel = f"{rel_dir}/test_clean_staged.py"
    (tmp_path / "server" / staged_rel).write_text(clean_body, encoding="utf-8")
    _git(tmp_path, "add", f"server/{staged_rel}")
    existing_file.write_text(clean_body, encoding="utf-8")
    assert find_guard_violations(tmp_path, "server/", None) == []

    for idx, bad_line in enumerate(
        (
            "@pytest.mark.skip\n",
            '@pytest.mark.skipif(True, reason="no")\n',
            "@pytest.mark.xfail\n",
            'pytest.skip("no")\n',
            'pytest.xfail("no")\n',
            'pytest.importorskip("missing")\n',
            "from pytest import skip\n",
        ),
        start=1,
    ):
        bad_rel = f"{rel_dir}/test_old_bad_{idx}.py"
        bad_file = tmp_path / "server" / bad_rel
        bad_file.write_text(
            f"import pytest\n{bad_line}def test_bad() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        violations = find_guard_violations(tmp_path, "server/", None)
        assert any("skip/xfail" in v and bad_rel in v for v in violations), (
            bad_line,
            violations,
        )
        bad_file.unlink()


def test_audit_prep_requirements_includes_allowlist_and_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`audit_prep` охватывает все requirements*.txt, `-r`/`--requirement` и циклы."""
    deployment = tmp_path / "deployment"
    nested = deployment / "nested"
    nested.mkdir(parents=True)

    for rel, content in (
        ("requirements-base.txt", "Flask==3.1.3\ngunicorn==27.0.1\nunused-base==0.1\n"),
        (
            "requirements.txt",
            "--extra-index-url https://example.com/simple\n"
            "-r requirements-base.txt\n-r nested/base.txt\n"
            "--requirement=nested/extra.txt\nmysqlclient==2.2.8\n",
        ),
        ("requirements-test.txt", "pytest==9.2.0\nunused-test-pkg==1.0.0\n"),
        (
            "requirements-dev.txt",
            "mypy==2.4.1\nruff==0.17.6\n-r requirements-base.txt\n"
            "-r nested/base.txt\n-r requirements-test.txt\n",
        ),
        ("nested/base.txt", "-r ../requirements.txt\n-r leaf.txt\nunused-nb==1.0\n"),
        ("nested/leaf.txt", "-r base.txt\nunused-leaf==2.0\n"),
        ("nested/extra.txt", "-r missing-file.txt\nunused-extra==3.0\n"),
    ):
        (deployment / rel).write_text(content, encoding="utf-8")

    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(audit_prep, "_collect_imported_roots", lambda: {"flask"})
    assert audit_prep._collect_unused_requirements() == [
        "- `deployment/nested/base.txt`: `unused-nb` не найден в импортах",
        "- `deployment/nested/extra.txt`: `unused-extra` не найден в импортах",
        "- `deployment/nested/leaf.txt`: `unused-leaf` не найден в импортах",
        "- `deployment/requirements-base.txt`: `unused-base` не найден в импортах",
        "- `deployment/requirements-test.txt`: `unused-test-pkg` не найден в импортах",
    ]


def _init_import_linter_project(root: Path) -> None:
    """Создаёт минимальное дерево `app/` и копирует реальный `pyproject.toml`."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        (quality_checks.SERVER_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    files: dict[str, str] = {
        "app/config.py": "VALUE = 1\n",
        "app/request_status.py": "OK = 0\n",
        "app/log.py": "from . import config\n",
        "app/db/scheme/__init__.py": "from . import base, user\n",
        "app/db/scheme/base.py": "import sqlalchemy\nINT32_MAX = 2147483647\n",
        "app/db/scheme/user.py": "from . import base\n",
        "app/db/article.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/article_feed.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/auth.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/comment.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/health.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/init_db.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/rows.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/db/user.py": "import sqlalchemy\nfrom . import scheme\n",
        "app/backend.py": "from .db import article, user\n",
        "app/api/decorators.py": "from .. import config, request_status\n",
        "app/api/errors.py": "from .. import request_status\n",
        "app/api/registry.py": "from .. import request_status\n",
        "app/api/text_rules.py": "MAX_LEN = 64\n",
        "app/api/shared.py": (
            "import sqlalchemy\nfrom ..db import auth, rows\n"
            "from ..db.scheme.base import INT32_MAX\n"
        ),
        "app/api/openapi.py": "from ..db.scheme.base import INT32_MAX\n",
        "app/api/validation.py": "from ..db import article\n",
        "app/api/schemas/__init__.py": "from . import articles, base\n",
        "app/api/schemas/base.py": "from ...db import scheme\n",
        "app/api/schemas/articles.py": (
            "from ...db.scheme.base import INT32_MAX\nfrom . import base\n"
        ),
        "app/api/routes/__init__.py": "from . import articles\n",
        "app/api/routes/articles.py": (
            "from ... import backend\nfrom ...db import article\n"
            "from .. import decorators, errors, registry, shared, text_rules\n"
            "from ..schemas import articles as article_schemas\n"
        ),
    }
    for rel_path, content in files.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _run_import_linter(project_root: Path) -> subprocess.CompletedProcess[str]:
    """Запускает реальный `lint-imports --no-cache` в изолированном `project_root`."""
    local_il = Path(sys.executable).parent / "lint-imports"
    il_bin = str(local_il) if local_il.exists() else shutil.which("lint-imports")
    assert il_bin is not None, "Не найден бинарник lint-imports"
    env = dict(os.environ, PYTHONPATH=str(project_root))
    return _run_cmd([il_bin, "--no-cache"], cwd=project_root, env=env)


def test_import_linter_contracts_for_routes_helpers_and_scheme(tmp_path: Path) -> None:
    """Контракты `import-linter` защищают `routes`, `api` helpers и `db.scheme`."""
    clean_root = tmp_path / "clean"
    _init_import_linter_project(clean_root)
    clean_proc = _run_import_linter(clean_root)
    assert clean_proc.returncode == 0, clean_proc.stdout + clean_proc.stderr

    route_cases = (
        ("r_scheme", "app/api/routes/articles.py", "from app.db import scheme\n"),
        (
            "r_new",
            "app/api/routes/communities.py",
            "from ...db.scheme.base import INT32_MAX\n",
        ),
        ("r_sa", "app/api/routes/articles.py", "import sqlalchemy\n"),
        ("r_orm", "app/api/routes/articles.py", "from sqlalchemy.orm import Session\n"),
    )
    for name, rel, bad_imp in route_cases:
        root = tmp_path / name
        _init_import_linter_project(root)
        target = root / rel
        prev = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(f"{prev}{bad_imp}", encoding="utf-8")
        proc = _run_import_linter(root)
        assert proc.returncode != 0
        assert (
            "API routes do not directly import DB scheme or SQLAlchemy BROKEN"
            in proc.stdout + proc.stderr
        )

    for helper in ("decorators", "errors", "registry", "text_rules"):
        for kind, bad_imp in (
            ("scheme", "from app.db.scheme import base\n"),
            ("sa", "import sqlalchemy\n"),
            ("shared", "from . import shared\n"),
        ):
            root = tmp_path / f"{helper}_{kind}"
            _init_import_linter_project(root)
            target = root / "app" / "api" / f"{helper}.py"
            target.write_text(
                target.read_text(encoding="utf-8") + bad_imp, encoding="utf-8"
            )
            proc = _run_import_linter(root)
            assert proc.returncode != 0
            assert (
                "API core helpers stay isolated from DB scheme and SQLAlchemy BROKEN"
                in proc.stdout + proc.stderr
            )

    scheme_cases = (
        (
            "new_mod",
            {"app/db/community.py": "TABLE = 'communities'\n"},
            "from .. import community\n",
        ),
        (
            "new_subpkg",
            {
                "app/db/drafts/__init__.py": "",
                "app/db/drafts/queries.py": "def get_draft() -> None:\n    pass\n",
            },
            "from app.db.drafts import queries\n",
        ),
        (
            "indirect",
            {
                "app/db/community.py": "TABLE = 'communities'\n",
                "app/helper.py": "from .db import community\n",
            },
            "from app import helper\n",
        ),
    )
    for name, extra, bad_imp in scheme_cases:
        root = tmp_path / name
        _init_import_linter_project(root)
        for rel, body in extra.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        su = root / "app" / "db" / "scheme" / "user.py"
        su.write_text(su.read_text(encoding="utf-8") + bad_imp, encoding="utf-8")
        proc = _run_import_linter(root)
        assert proc.returncode != 0
        assert (
            "DB scheme stays isolated from queries and upper layers BROKEN"
            in proc.stdout + proc.stderr
        )


def test_collect_vulture_orphans_field_validator_and_empty_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`vulture` ловит мёртвый код, пропускает `@field_validator` и пустое дерево."""
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path / "empty")
    (tmp_path / "empty").mkdir()
    assert quality_checks.collect_vulture_findings(sys.executable) == []

    monkeypatch.undo()
    real_pyproject = (quality_checks.SERVER_ROOT / "pyproject.toml").read_text(
        encoding="utf-8"
    )

    repo_root = tmp_path / "tests" / "repo" / "server"
    for rel, body in (
        ("pyproject.toml", real_pyproject),
        ("quality/vulture_whitelist.py", ""),
        (
            "start.py",
            "from quality.helper import live_quality\n"
            "from app.mod import live_helper\n"
            "from app.schema import SampleModel\n"
            '_ = (live_helper(), live_quality(), SampleModel(title="ok").title)\n',
        ),
        (
            "app/mod.py",
            "def live_helper() -> int:\n    return 1\n"
            "def orphan_from_unit_test() -> int:\n    return 2\n"
            "def orphan_from_nested_test() -> int:\n    return 3\n"
            "def orphan_from_conftest() -> int:\n    return 4\n",
        ),
        (
            "app/schema.py",
            "from pydantic import BaseModel, field_validator\n"
            "class SampleModel(BaseModel):\n    title: str\n"
            '    @field_validator("title", mode="before")\n    @classmethod\n'
            "    def _check_title(cls, value: str) -> str:\n"
            "        _ = cls.model_fields\n        return value\n",
        ),
        (
            "app/tests/test_mod.py",
            "from app.mod import orphan_from_unit_test\n"
            "def test_it() -> None:\n    assert orphan_from_unit_test() == 2\n",
        ),
        (
            "app/pkg/tests/test_pkg.py",
            "from app.mod import orphan_from_nested_test\n"
            "def test_nested() -> None:\n    assert orphan_from_nested_test() == 3\n",
        ),
        (
            "app/conftest.py",
            "from app.mod import orphan_from_conftest\n_ = orphan_from_conftest()\n",
        ),
        (
            "quality/helper.py",
            "def live_quality() -> int:\n    return 5\n"
            "def orphan_from_quality_test() -> int:\n    return 6\n",
        ),
        (
            "quality/tests/test_helper.py",
            "from quality.helper import orphan_from_quality_test\n"
            "def test_helper() -> None:\n    assert orphan_from_quality_test() == 6\n",
        ),
    ):
        p = repo_root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    findings = quality_checks.collect_vulture_findings(sys.executable)
    assert {(f.file, f.code) for f in findings} == {
        ("app/mod.py", "unused function 'orphan_from_unit_test' (60% confidence)"),
        ("app/mod.py", "unused function 'orphan_from_nested_test' (60% confidence)"),
        ("app/mod.py", "unused function 'orphan_from_conftest' (60% confidence)"),
        (
            "quality/helper.py",
            "unused function 'orphan_from_quality_test' (60% confidence)",
        ),
    }


def test_guard_base_ref_blocks_staged_only_changes_with_clean_worktree(
    tmp_path: Path,
) -> None:
    """Режим `--base <ref>` ловит staged-only правки при чистом working tree."""
    _init_git_repo(tmp_path)
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "app.ts").write_text(
        "export const a = 1;\n", encoding="utf-8"
    )
    _git(tmp_path, "add", "client/app.ts")
    _git(tmp_path, "commit", "-q", "-m", "add client file")
    assert find_guard_violations(tmp_path, "server/", "HEAD") == []

    srv = tmp_path / "server"
    (srv / "pyproject.toml").write_text(
        "[tool.ruff]\nline-length = 120\n", encoding="utf-8"
    )
    (srv / "app" / "app.py").write_text(
        "x = 1  # noqa: F401\ny: int = 'bad'  # type: ignore[assignment]\n",
        encoding="utf-8",
    )
    (srv / "tests" / "routes" / "test_demo.py").write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert False\n",
        encoding="utf-8",
    )
    staged_mock = srv / "tests" / "routes" / "test_staged_mock.py"
    staged_mock.write_text(
        "from unittest.mock import patch\ndef test_bad() -> None:\n"
        "    with patch('app.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "client" / "app.ts").write_text(
        "export const a = 2;\n", encoding="utf-8"
    )

    _git(
        tmp_path,
        "add",
        "server/pyproject.toml",
        "server/app/app.py",
        "server/tests/routes/test_demo.py",
        "server/tests/routes/test_staged_mock.py",
        "client/app.ts",
    )
    _git(
        tmp_path,
        "restore",
        "--worktree",
        "--source=HEAD",
        "server/pyproject.toml",
        "server/app/app.py",
        "server/tests/routes/test_demo.py",
        "client/app.ts",
    )
    staged_mock.write_text(
        "def test_bad() -> None:\n    assert True\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", "HEAD")
    for needle in (
        "pyproject.toml",
        "noqa",
        "type-ignore",
        "skip/xfail",
        "изменена или удалена строка защищённого теста",
        "Запрещённый мок внутреннего модуля",
        "client/app.ts",
    ):
        assert any(needle in v for v in violations), (needle, violations)

    staged_mock.unlink()
    assert any(
        "Запрещённый мок внутреннего модуля" in v and "test_staged_mock.py" in v
        for v in find_guard_violations(tmp_path, "server/", "HEAD")
    )


def test_guard_and_hooks_non_ascii_paths(tmp_path: Path) -> None:
    """`run_git` с `-c core.quotepath=false` и pre-commit хук работают с не-ASCII."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "config", "core.quotepath", "true")
    srv = tmp_path / "server"

    (srv / "tests" / "routes" / "test_чистый.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []
    assert find_guard_violations(tmp_path, "server/", "HEAD") == []

    bad_file = srv / "tests" / "routes" / "test_тест.py"
    bad_file.write_text(
        "import pytest\nfrom unittest.mock import patch\n@pytest.mark.skip\n"
        "def test_bad() -> None:\n    x = 1  # noqa: F401\n"
        "    with patch('app.db.user.get_user'):\n        assert x == 1\n",
        encoding="utf-8",
    )
    for base_ref in (None, "HEAD"):
        v = find_guard_violations(tmp_path, "server/", base_ref)
        for tag in ("skip/xfail", "noqa", "Запрещённый мок внутреннего модуля"):
            assert any(
                tag in item and "tests/routes/test_тест.py" in item for item in v
            )

    _git(tmp_path, "add", "server/tests/routes/test_тест.py")
    bad_file.write_text("def test_bad() -> None:\n    assert True\n", encoding="utf-8")
    for base_ref in (None, "HEAD"):
        v = find_guard_violations(tmp_path, "server/", base_ref)
        for tag in ("skip/xfail", "noqa", "Запрещённый мок внутреннего модуля"):
            assert any(
                tag in item and "tests/routes/test_тест.py" in item for item in v
            )

    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "тест.ts").write_text(
        "export const x = 1;\n", encoding="utf-8"
    )
    assert any(
        "client/тест.ts" in v for v in find_guard_violations(tmp_path, "server/", None)
    )

    # Pre-commit хук запускает verify.sh на не-ASCII пути.
    dst_installer = srv / "quality" / "install-hooks.sh"
    dst_installer.write_text(
        (quality_checks.SERVER_ROOT / "quality" / "install-hooks.sh").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    dst_installer.chmod(0o755)
    marker = tmp_path / "verify_ran.txt"
    stub_verify = srv / "quality" / "verify.sh"
    stub_verify.write_text(
        f'#!/usr/bin/env bash\necho triggered > "{marker}"\n', encoding="utf-8"
    )
    stub_verify.chmod(0o755)
    assert _run_cmd(["bash", str(dst_installer)], cwd=tmp_path).returncode == 0
    (srv / "app" / "модуль.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "server/app/модуль.py")
    assert (
        _run_cmd([str(tmp_path / ".git/hooks/pre-commit")], cwd=tmp_path).returncode
        == 0
    )
    assert marker.read_text(encoding="utf-8").strip() == "triggered"


def test_spec_guard_approve_canonical_manifest_and_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`spec_guard approve` нормализует LF, исключает `tasks.md` и проверяет флаг."""
    srv = str(tmp_path / "server")
    change_dir = _create_demo_change(
        tmp_path, "0999-demo", spec_required=True, with_spec=True, with_design=True
    )
    (change_dir / "spec.md").write_bytes(b"# Spec\r\n\r\n### REQ-SYS-999. Demo\r\n")

    assert (
        spec_guard.main(["approve", "--change", "0999-demo", "--server-root", srv]) == 0
    )
    assert (
        "Закоммитьте server/changes/0999-demo/approved.sha256"
        in capsys.readouterr().out
    )

    lines = (change_dir / "approved.sha256").read_text(encoding="utf-8").splitlines()
    assert [ln.split("  ", 1)[1] for ln in lines] == [
        "proposal.md",
        "spec.md",
        "design.md",
    ]
    (change_dir / "spec.md").write_bytes(b"# Spec\n\n### REQ-SYS-999. Demo\n")
    assert spec_guard.verify_approved_dir(change_dir) == []

    missing_spec = _create_demo_change(
        tmp_path, "0998-no-spec", spec_required=True, with_spec=False
    )
    assert (
        spec_guard.main(
            ["approve", "--change", missing_spec.name, "--server-root", srv]
        )
        == 1
    )

    no_spec = _create_demo_change(
        tmp_path, "0997-infra", spec_required=False, with_spec=False
    )
    assert (
        spec_guard.main(["approve", "--change", no_spec.name, "--server-root", srv])
        == 0
    )
    entries = spec_guard.parse_approved_manifest(
        (no_spec / "approved.sha256").read_text(encoding="utf-8")
    )
    assert list(entries.keys()) == ["proposal.md"]

    empty_flag = tmp_path / "server" / "changes" / "0996-empty-flag"
    empty_flag.mkdir(parents=True)
    (empty_flag / "proposal.md").write_text(
        "---\nid: 0996\nspec_required:\n---\n# Empty\n", encoding="utf-8"
    )
    for bad_slug in (empty_flag.name, "../escape"):
        assert (
            spec_guard.main(["approve", "--change", bad_slug, "--server-root", srv])
            == 1
        )
    (no_spec / "proposal.md").unlink()
    assert (
        spec_guard.main(["approve", "--change", no_spec.name, "--server-root", srv])
        == 1
    )


def test_guard_approved_sha256_head_protection_and_non_ascii(tmp_path: Path) -> None:
    """Защита `approved.sha256` от `HEAD` на ветке фичи, не-ASCII slug и удаление."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    _git(tmp_path, "checkout", "-q", "-b", "change-0999-demo")

    change_dir = _create_demo_change(
        tmp_path, "0999-demo", spec_required=True, with_spec=True, with_design=True
    )
    approved_path = spec_guard.generate_approved_sha256(change_dir)
    rel_app = "server/changes/0999-demo/approved.sha256"

    # Untracked (?) и staged (A) approved.sha256 блокируются; после коммита — PASS.
    assert any(
        "approved.sha256" in v and "(?)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "add", "server/changes/0999-demo")
    assert any(
        "approved.sha256" in v and "(A)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "commit", "-q", "-m", "approve spec")
    assert find_guard_violations(tmp_path, "server/", None) == []

    # tasks.md и ROADMAP.md можно править свободно.
    (change_dir / "tasks.md").write_text("- [x] Step 1\n", encoding="utf-8")
    (tmp_path / "server" / "changes" / "ROADMAP.md").write_text(
        "# R\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Правка spec.md в WT и staged-only блокируется.
    orig_spec = (change_dir / "spec.md").read_text(encoding="utf-8")
    (change_dir / "spec.md").write_text(orig_spec + "!", encoding="utf-8")
    assert any(
        "changes/0999-demo/spec.md" in v and "изменён после утверждения" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "add", "server/changes/0999-demo/spec.md")
    _git(
        tmp_path,
        "restore",
        "--worktree",
        "--source=HEAD",
        "server/changes/0999-demo/spec.md",
    )
    v_staged = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "changes/0999-demo/spec.md" in v and "git-индексе" in v for v in v_staged
    )
    assert not any("изменён после утверждения" in v for v in v_staged)
    _git(tmp_path, "reset", "-q", "HEAD", "--", "server/changes/0999-demo/spec.md")

    # Перезапись approved.sha256 (WT и staged-only) блокируется.
    orig_app = approved_path.read_text(encoding="utf-8")
    approved_path.write_text(orig_app + "# tampered\n", encoding="utf-8")
    v_tamp = find_guard_violations(tmp_path, "server/", None)
    assert any("approved.sha256" in v and "(M)" in v for v in v_tamp)
    assert any("Битый" in v for v in v_tamp)
    _git(tmp_path, "add", rel_app)
    approved_path.write_text(orig_app, encoding="utf-8")
    assert any(
        "approved.sha256" in v and "(M)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "reset", "-q", "HEAD", "--", rel_app)

    # Одиночное удаление approved.sha256 (WT и --cached) и удаление design.md -> FAIL.
    approved_path.unlink()
    assert any(
        "approved.sha256" in v and "(D)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", rel_app)
    _git(tmp_path, "rm", "-q", "--cached", rel_app)
    assert any(
        "approved.sha256" in v and "(D)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "reset", "-q", "HEAD", "--", rel_app)

    (change_dir / "design.md").unlink()
    assert any(
        "Отсутствует файл changes/0999-demo/design.md" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", "server/changes/0999-demo/design.md")

    # approved_protected.json не может одобрить approved.sha256, а битый staged ловится.
    with pytest.raises(ValueError, match="не относится к защищённым"):
        protected_approval.approve_protected_changes(
            tmp_path,
            "server/",
            "0999-demo",
            ["changes/0999-demo/approved.sha256"],
            "Попытка обойти spec gate",
        )
    approved_path.write_text("not-a-valid-hash  proposal.md\n", encoding="utf-8")
    _git(tmp_path, "add", rel_app)
    approved_path.write_text(orig_app, encoding="utf-8")
    v_broken_staged = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "Битый staged-файл changes/0999-demo/approved.sha256" in v
        for v in v_broken_staged
    )
    assert any("approved.sha256" in v and "(M)" in v for v in v_broken_staged)
    _git(tmp_path, "reset", "-q", "HEAD", "--", rel_app)
    _git(tmp_path, "checkout", "--", "server/changes/0999-demo")

    # Полное удаление (rm -rf и git rm -rf) -> PASS.
    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []
    _git(tmp_path, "checkout", "--", "server/changes/0999-demo")
    _git(tmp_path, "rm", "-rq", "server/changes/0999-demo")
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Не-ASCII slug и гибридное staged-удаление fail-closed.
    _git(tmp_path, "config", "core.quotepath", "true")
    ru_dir = _create_demo_change(tmp_path, "0999-демо", spec_required=True)
    spec_guard.generate_approved_sha256(ru_dir)
    _git(tmp_path, "add", "server/changes/0999-демо")
    _git(tmp_path, "commit", "-q", "-m", "approve non-ascii spec")
    (ru_dir / "spec.md").write_text("# Changed\n", encoding="utf-8")
    assert any(
        "changes/0999-демо/spec.md" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", "server/changes/0999-демо/spec.md")
    _git(tmp_path, "rm", "-rq", "--cached", "server/changes/0999-демо")
    assert any(
        "changes/0999-демо/approved.sha256" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    shutil.rmtree(ru_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_review_gate_diff_and_spec_review_scenarios(tmp_path: Path) -> None:
    """`review_gate`: 5 сценариев diff_review, staged/non-ASCII, spec_review и CLI."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "config", "core.quotepath", "true")
    (tmp_path / "server" / "app" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "server" / "app" / "новый.py").write_text("y = 1\n", encoding="utf-8")
    fp = spec_guard.compute_diff_fingerprint(tmp_path, "server/")

    def _payload(
        *,
        verdict: str = "APPROVE",
        target_fp: str = fp,
        acceptance: list[dict[str, str]] | None = None,
        findings: list[dict[str, str]] | None = None,
    ) -> str:
        return json.dumps(
            {
                "mode": "diff_review",
                "target_fingerprint": target_fp,
                "verdict": verdict,
                "acceptance": (
                    acceptance
                    if acceptance is not None
                    else [{"id": "AC-01", "status": "PASS", "evidence": "pytest ok"}]
                ),
                "findings": findings if findings is not None else [],
            }
        )

    ok_a, errs_a = review_gate.evaluate_review_verdict(
        _payload(
            findings=[{"severity": "MINOR", "location": "app/app.py:1", "summary": "m"}]
        ),
        tmp_path,
        "server/",
    )
    assert ok_a and errs_a == []

    for sev in ("MAJOR", "BLOCKER"):
        ok_b, errs_b = review_gate.evaluate_review_verdict(
            _payload(
                findings=[{"severity": sev, "location": "app/app.py:1", "summary": "b"}]
            ),
            tmp_path,
            "server/",
        )
        assert not ok_b and any(sev in e for e in errs_b)

    for st in ("INSUFFICIENT_EVIDENCE", "FAIL"):
        ok_c, errs_c = review_gate.evaluate_review_verdict(
            _payload(acceptance=[{"id": "AC-01", "status": st, "evidence": "no"}]),
            tmp_path,
            "server/",
        )
        assert not ok_c and any(st in e for e in errs_c)

    ok_bad_json, errs_bad_json = review_gate.evaluate_review_verdict(
        "{broken", tmp_path, "server/"
    )
    assert not ok_bad_json and any("Невалидный JSON" in e for e in errs_bad_json)
    ok_empty, errs_empty = review_gate.evaluate_review_verdict(
        _payload(acceptance=[]), tmp_path, "server/"
    )
    assert not ok_empty and any("acceptance" in e for e in errs_empty)

    base_dict: dict[str, object] = {
        "mode": "diff_review",
        "target_fingerprint": fp,
        "verdict": "APPROVE",
        "acceptance": [{"id": "AC-01", "status": "PASS", "evidence": "ok"}],
        "findings": [{"severity": "MINOR", "location": "app/app.py:1", "summary": "n"}],
    }
    for key in ("mode", "target_fingerprint", "verdict", "acceptance", "findings"):
        ok_m, errs_m = review_gate.evaluate_review_verdict(
            json.dumps({k: v for k, v in base_dict.items() if k != key}),
            tmp_path,
            "server/",
        )
        assert not ok_m and any(key in e for e in errs_m)

    for bad_ac in (
        {"status": "PASS", "evidence": "ok"},
        {"id": "AC-01", "status": "UNKNOWN", "evidence": "ok"},
        {"id": "AC-01", "status": "PASS", "evidence": "   "},
    ):
        ok_ac, errs_ac = review_gate.evaluate_review_verdict(
            json.dumps({**base_dict, "acceptance": [bad_ac]}), tmp_path, "server/"
        )
        assert not ok_ac and errs_ac

    ok_dup, errs_dup = review_gate.evaluate_review_verdict(
        json.dumps(
            {
                **base_dict,
                "acceptance": [
                    {"id": "AC-01", "status": "PASS", "evidence": "1"},
                    {"id": "AC-01", "status": "PASS", "evidence": "2"},
                ],
            }
        ),
        tmp_path,
        "server/",
    )
    assert not ok_dup and any("Дублирующийся" in e for e in errs_dup)

    for bad_find in (
        {"location": "a:1", "summary": "x"},
        {"severity": "CRITICAL", "location": "a:1", "summary": "x"},
        {"severity": "MINOR", "location": "", "summary": "x"},
        {"severity": "MINOR", "location": "a:1", "summary": ""},
    ):
        ok_f, errs_f = review_gate.evaluate_review_verdict(
            json.dumps({**base_dict, "findings": [bad_find]}), tmp_path, "server/"
        )
        assert not ok_f and errs_f

    for field, bad_val in (("mode", "unknown_review"), ("verdict", "MAYBE")):
        ok_v, errs_v = review_gate.evaluate_review_verdict(
            json.dumps({**base_dict, field: bad_val}), tmp_path, "server/"
        )
        assert not ok_v and any(field in e for e in errs_v)

    ok_rej, errs_rej = review_gate.evaluate_review_verdict(
        _payload(
            verdict="REJECT",
            findings=[
                {"severity": "MAJOR", "location": "app/app.py:1", "summary": "b"}
            ],
        ),
        tmp_path,
        "server/",
    )
    assert not ok_rej and any("REJECT" in e for e in errs_rej)

    # Старый fingerprint после правки non-ASCII untracked и staged-only -> FAIL.
    (tmp_path / "server" / "app" / "новый.py").write_text("y = 2\n", encoding="utf-8")
    ok_d1, errs_d1 = review_gate.evaluate_review_verdict(
        _payload(), tmp_path, "server/"
    )
    assert not ok_d1 and any("target_fingerprint" in e for e in errs_d1)

    fp_staged = spec_guard.compute_diff_fingerprint(tmp_path, "server/")
    (tmp_path / "server" / "app" / "app.py").write_text("x = 99\n", encoding="utf-8")
    _git(tmp_path, "add", "server/app/app.py")
    (tmp_path / "server" / "app" / "app.py").write_text("x = 2\n", encoding="utf-8")
    ok_d2, errs_d2 = review_gate.evaluate_review_verdict(
        _payload(target_fp=fp_staged), tmp_path, "server/"
    )
    assert not ok_d2 and any("target_fingerprint" in e for e in errs_d2)

    # spec_review CLI, независимость от tasks.md и fail-closed проверки.
    for name in ("guard_git.py", "spec_guard.py", "review_gate.py"):
        (tmp_path / "server" / "quality" / name).write_text(
            (quality_checks.SERVER_ROOT / "quality" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    change_dir = _create_demo_change(tmp_path, "0999-demo", spec_required=True)
    verdict_file = tmp_path / "verdict.json"
    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": spec_guard.compute_spec_fingerprint(change_dir),
                "verdict": "APPROVE",
                "acceptance": [
                    {"id": "REQ-SYS-999", "status": "PASS", "evidence": "s"}
                ],
                "findings": [
                    {"severity": "MINOR", "location": "spec.md:1", "summary": "m"}
                ],
            }
        ),
        encoding="utf-8",
    )
    gate_script = tmp_path / "server" / "quality" / "review_gate.py"
    env = dict(os.environ, PYTHONPATH=str(tmp_path / "server" / "quality"))
    (change_dir / "tasks.md").write_text("- [x] Step 1\n", encoding="utf-8")
    assert (
        _run_cmd(
            [
                sys.executable,
                str(gate_script),
                "--file",
                str(verdict_file),
                "--change",
                "0999-demo",
            ],
            cwd=tmp_path / "server",
            env=env,
        ).returncode
        == 0
    )

    (change_dir / "spec.md").write_text(
        "# Spec\n\n### REQ-SYS-999. Demo!\n", encoding="utf-8"
    )
    stale = _run_cmd(
        [
            sys.executable,
            str(gate_script),
            "--file",
            str(verdict_file),
            "--change",
            "0999-demo",
        ],
        cwd=tmp_path / "server",
        env=env,
    )
    assert stale.returncode == 1 and "target_fingerprint" in stale.stderr

    no_change = _run_cmd(
        [sys.executable, str(gate_script), "--file", str(verdict_file)],
        cwd=tmp_path / "server",
        env=env,
    )
    assert no_change.returncode == 1 and "--change" in no_change.stderr

    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": spec_guard.compute_spec_fingerprint(change_dir),
                "verdict": "APPROVE",
                "acceptance": [],
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    empty_ac = _run_cmd(
        [
            sys.executable,
            str(gate_script),
            "--file",
            str(verdict_file),
            "--change",
            "0999-demo",
            "--allow-empty-acceptance",
        ],
        cwd=tmp_path / "server",
        env=env,
    )
    assert empty_ac.returncode == 1 and "acceptance" in empty_ac.stderr


def test_makefile_human_gate_and_review_targets(tmp_path: Path) -> None:
    """Реальные цели `approve-spec`, `check-review`, `approve-test-change`,
    `approve-protected` и `fingerprint`.
    """
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    for rel in (
        "Makefile",
        "quality/guard_git.py",
        "quality/protected_approval.py",
        "quality/spec_guard.py",
        "quality/review_gate.py",
        "quality/test_approval.py",
    ):
        (srv / rel).write_text(
            (quality_checks.SERVER_ROOT / rel).read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    # Убираем PYTHONPATH и переменные внешнего make (MAKELEVEL/MAKEFLAGS),
    # чтобы запуск внутри `make verify` не печатал `make[1]: Entering directory`.
    no_pp_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PYTHONPATH", "MAKELEVEL", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"}
    }
    change_dir = _create_demo_change(tmp_path, "0999-demo", spec_required=True)
    assert _run_cmd(["make", "approve-spec"], cwd=srv, env=no_pp_env).returncode != 0
    assert _run_cmd(["make", "check-review"], cwd=srv, env=no_pp_env).returncode != 0
    assert (
        _run_cmd(
            [
                "make",
                "approve-test-change",
                "CHANGE=0999-demo",
                "FILE=tests/routes/test_demo.py",
            ],
            cwd=srv,
            env=no_pp_env,
        ).returncode
        != 0
    )
    assert (
        _run_cmd(
            [
                "make",
                "approve-protected",
                "CHANGE=0999-demo",
                "FILE=pyproject.toml",
            ],
            cwd=srv,
            env=no_pp_env,
        ).returncode
        != 0
    )

    approved = _run_cmd(
        ["make", "approve-spec", "CHANGE=0999-demo"], cwd=srv, env=no_pp_env
    )
    assert approved.returncode == 0 and "Закоммитьте" in approved.stdout
    assert (change_dir / "approved.sha256").is_file()

    verdict_file = tmp_path / "verdict.json"
    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": spec_guard.compute_spec_fingerprint(change_dir),
                "verdict": "APPROVE",
                "acceptance": [{"id": "AC-01", "status": "PASS", "evidence": "ok"}],
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    assert (
        _run_cmd(
            ["make", "check-review", f"FILE={verdict_file}", "CHANGE=0999-demo"],
            cwd=srv,
            env=no_pp_env,
        ).returncode
        == 0
    )

    ok_t = _run_cmd(
        [
            "make",
            "approve-test-change",
            "CHANGE=0999-demo",
            "FILE=tests/routes/test_demo.py",
            "REASON=Изменение контракта API",
        ],
        cwd=srv,
        env=no_pp_env,
    )
    assert ok_t.returncode == 0, ok_t.stderr
    parsed = test_approval.parse_approved_tests_manifest(
        (change_dir / "approved_tests.json").read_text(encoding="utf-8")
    )
    assert parsed["tests/routes/test_demo.py"][1] == "Изменение контракта API"

    ok_p = _run_cmd(
        [
            "make",
            "approve-protected",
            "CHANGE=0999-demo",
            "FILE=pyproject.toml,quality/brand_new.py",
            "REASON=Новое правило Quality Gate",
        ],
        cwd=srv,
        env=no_pp_env,
    )
    assert ok_p.returncode == 0, ok_p.stderr
    parsed_prot = protected_approval.parse_approved_protected_manifest(
        (change_dir / "approved_protected.json").read_text(encoding="utf-8")
    )
    assert parsed_prot["pyproject.toml"][0] is not None
    assert parsed_prot["pyproject.toml"][1] == "Новое правило Quality Gate"
    assert parsed_prot["quality/brand_new.py"] == (None, "Новое правило Quality Gate")

    # Цель make fingerprint работает без внешнего PYTHONPATH.
    fp_default = _run_cmd(["make", "fingerprint"], cwd=srv, env=no_pp_env)
    assert fp_default.returncode == 0, fp_default.stderr
    assert fp_default.stdout.strip() == spec_guard.compute_diff_fingerprint(
        tmp_path, "server/"
    )

    fp_base = _run_cmd(
        ["make", "fingerprint", "MODE=diff_review", "BASE=HEAD"],
        cwd=srv,
        env=no_pp_env,
    )
    assert fp_base.returncode == 0, fp_base.stderr
    assert fp_base.stdout.strip() == spec_guard.compute_diff_fingerprint(
        tmp_path, "server/", "HEAD"
    )

    fp_spec = _run_cmd(
        ["make", "fingerprint", "MODE=spec_review", "CHANGE=0999-demo"],
        cwd=srv,
        env=no_pp_env,
    )
    assert fp_spec.returncode == 0, fp_spec.stderr
    assert fp_spec.stdout.strip() == spec_guard.compute_spec_fingerprint(change_dir)

    assert (
        _run_cmd(
            ["make", "fingerprint", "MODE=spec_review"], cwd=srv, env=no_pp_env
        ).returncode
        != 0
    )
    assert (
        _run_cmd(
            ["make", "fingerprint", "MODE=invalid"], cwd=srv, env=no_pp_env
        ).returncode
        != 0
    )


def test_guard_five_categories_and_move_bypass_blocked(tmp_path: Path) -> None:
    """Группы 1–4 защищены от правок/удалений/переносов, группа 5 свободна;
    skip/моки/подавления блокируются во всех 5 группах.
    """
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    srv = tmp_path / "server"
    category_files = {
        "spec": "tests/spec/routes/test_a.py",
        "security": "tests/security/e2e/test_b.py",
        "infra": "tests/infra/perf/test_c.py",
        "quality": "tests/quality/test_d.py",
        "quality_dir": "quality/tests/test_e.py",
        "internal": "app/db/tests/test_internal.py",
    }
    for rel in category_files.values():
        p = srv / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("def test_one() -> None:\n    assert True\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add 5 categories")
    _git(tmp_path, "checkout", "-q", "-b", "change-0910-cats")

    assert classify_test_category("tests/spec/routes/test_a.py") == "spec"
    assert classify_test_category("tests/security/e2e/test_b.py") == "security"
    assert classify_test_category("tests/infra/perf/test_c.py") == "infra"
    assert classify_test_category("tests/quality/test_d.py") == "quality"
    assert classify_test_category("quality/tests/test_e.py") == "quality"
    assert classify_test_category("app/db/tests/test_internal.py") == "internal"
    assert not is_protected_file("quality/tests/test_e.py")
    assert is_protected_file("quality/guard.py")
    assert is_protected_file("tests/helpers.py")
    assert is_protected_file("app/tests/db_guard.py")

    internal_p = srv / category_files["internal"]
    internal_p.write_text(
        "def test_one() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []
    internal_p.unlink()
    assert find_guard_violations(tmp_path, "server/", None) == []

    internal_p.write_text(
        "import pytest\nfrom unittest.mock import patch\n"
        "@pytest.mark.skip\ndef test_bad() -> None:  # noqa: F401\n"
        "    with patch('app.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    v_int = find_guard_violations(tmp_path, "server/", None)
    assert any("skip/xfail" in v for v in v_int)
    assert any("app.db.user.get_user" in v for v in v_int)
    assert any("noqa" in v for v in v_int)
    _git(tmp_path, "checkout", "--", f"server/{category_files['internal']}")

    for key in ("spec", "security", "infra", "quality", "quality_dir"):
        p = srv / category_files[key]
        p.write_text(
            p.read_text(encoding="utf-8") + "\ndef test_two() -> None:\n    assert 1\n",
            encoding="utf-8",
        )
    assert find_guard_violations(tmp_path, "server/", None) == []
    _git(tmp_path, "checkout", "--", "server/")

    for key, tag in (
        ("spec", "[spec]"),
        ("security", "[security]"),
        ("infra", "[infra]"),
        ("quality", "[quality]"),
        ("quality_dir", "[quality]"),
    ):
        (srv / category_files[key]).write_text(
            "def test_one() -> None:\n    assert False\n", encoding="utf-8"
        )
        assert any(
            tag in item and category_files[key] in item
            for item in find_guard_violations(tmp_path, "server/", None)
        )
        _git(tmp_path, "checkout", "--", f"server/{category_files[key]}")

    q_bypass = srv / "quality" / "tests" / "test_bypass.py"
    q_bypass.write_text(
        "import pytest\nfrom unittest.mock import patch\n@pytest.mark.skip\n"
        "def test_skip() -> None:\n"
        "    with patch('app.db.user.get_user'):\n"
        "        assert True\n",
        encoding="utf-8",
    )
    v_q = find_guard_violations(tmp_path, "server/", None)
    assert any("skip/xfail" in item and "test_bypass.py" in item for item in v_q)
    assert any(
        "app.db.user.get_user" in item and "test_bypass.py" in item for item in v_q
    )

    q_bypass.write_text(
        "import quality_checks\ndef test_legit(monkeypatch, tmp_path) -> None:\n"
        '    fixture = "@pytest.mark.skip\\n"\n'
        '    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)\n'
        "    assert fixture\n",
        encoding="utf-8",
    )
    assert find_guard_violations(tmp_path, "server/", None) == []
    q_bypass.unlink()

    _git(
        tmp_path,
        "mv",
        "server/tests/spec/routes/test_a.py",
        "server/app/db/tests/test_a.py",
    )
    assert any(
        "[spec]" in item and "tests/spec/routes/test_a.py" in item
        for item in find_guard_violations(tmp_path, "server/", None)
    )


def test_guard_approved_tests_human_gate_and_head_protection(tmp_path: Path) -> None:
    """`approved_tests.json` защищён от HEAD, fail-closed и при удалении папки."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    srv = tmp_path / "server"
    spec_a = srv / "tests" / "spec" / "routes" / "test_a.py"
    spec_b = srv / "tests" / "spec" / "routes" / "test_b.py"
    spec_a.parent.mkdir(parents=True, exist_ok=True)
    spec_a.write_text("def test_a() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    spec_b.write_text("def test_b() -> None:\n    assert 2 == 2\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "add spec tests")
    _git(tmp_path, "checkout", "-q", "-b", "change-0911-gate")
    change_dir = _create_demo_change(tmp_path, "0911-gate", spec_required=False)
    _git(tmp_path, "add", "server/changes/0911-gate")
    _git(tmp_path, "commit", "-q", "-m", "add proposal")

    with pytest.raises(ValueError, match="Причина"):
        test_approval.approve_test_changes(
            tmp_path, "server/", "0911-gate", ["tests/spec/routes/test_a.py"], "   "
        )
    with pytest.raises(ValueError, match="не относится к защищённым"):
        test_approval.approve_test_changes(
            tmp_path, "server/", "0911-gate", ["app/db/tests/test_x.py"], "Причина"
        )

    manifest = test_approval.approve_test_changes(
        tmp_path,
        "server/",
        "0911-gate",
        ["tests/spec/routes/test_a.py"],
        "ADR 0035: изменилось правило ответа",
    )
    spec_a.write_text("def test_a() -> None:\n    assert 10 == 10\n", encoding="utf-8")
    v_untr = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_tests.json" in v for v in v_untr)
    assert any("tests/spec/routes/test_a.py" in v for v in v_untr)

    _git(tmp_path, "add", str(manifest))
    assert any(
        "approved_tests.json" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )

    _git(tmp_path, "commit", "-q", "-m", "approve test_a")
    assert find_guard_violations(tmp_path, "server/", None) == []

    spec_b.write_text("def test_b() -> None:\n    assert 20 == 20\n", encoding="utf-8")
    assert any(
        "tests/spec/routes/test_b.py" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", "server/tests/spec/routes/test_b.py")

    orig_manifest = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        orig_manifest.replace("изменилось", "подменено"), encoding="utf-8"
    )
    assert any(
        "approved_tests.json" in v and "(M)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "add", str(manifest))
    assert any(
        "approved_tests.json" in v and "(M)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "reset", "-q", "HEAD", "--", str(manifest))
    _git(tmp_path, "checkout", "--", str(manifest))

    manifest.unlink()
    assert any(
        "approved_tests.json" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", str(manifest))

    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []

    _git(tmp_path, "checkout", "--", str(change_dir))
    manifest.write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "path": "tests/spec/routes/test_a.py",
                        "base_sha256": "0" * 64,
                        "reason": "Устаревший хеш",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    _git(tmp_path, "add", str(manifest))
    _git(tmp_path, "commit", "-q", "-m", "bad sha")
    v_sha = find_guard_violations(tmp_path, "server/", None)
    assert any("base_sha256" in v for v in v_sha)
    assert any("tests/spec/routes/test_a.py" in v for v in v_sha)


def test_check_coverage_tiered_thresholds_and_fail_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`check_coverage`: пороги Tier 1/2/3, пол файла, общий порог и fail-closed."""

    def _entry(
        cov_l: int, num_l: int, cov_b: int = 0, num_b: int = 0
    ) -> dict[str, object]:
        return {
            "summary": {
                "covered_lines": cov_l,
                "num_statements": num_l,
                "covered_branches": cov_b,
                "num_branches": num_b,
            }
        }

    # 1. Happy path: все 3 уровня + общий app/ проходят.
    ok_payload = {
        "files": {
            "/app/app/backend.py": _entry(96, 100),
            "/app/app/db/user.py": _entry(194, 200),
            "/app/app/api/routes/users.py": _entry(88, 100),
            "/app/app/config.py": _entry(75, 100),
            "/app/start.py": _entry(70, 100),
        }
    }
    cov_file = tmp_path / "coverage.json"
    cov_file.write_text(json.dumps(ok_payload), encoding="utf-8")
    assert check_coverage.main([str(cov_file)]) == 0
    assert "COVERAGE GATE PASSED" in capsys.readouterr().out

    # 2. Tier 1 file floor (< 90%) падает, даже если средняя по группе >= 95%.
    floor_payload = {
        "files": {
            "app/backend.py": _entry(89, 100),
            "app/db/user.py": _entry(300, 300),
            "app/api/routes/users.py": _entry(90, 100),
            "app/config.py": _entry(80, 100),
        }
    }
    _, floor_errs = check_coverage.evaluate_coverage(floor_payload)
    assert any(
        "file floor" in e and "app/backend.py" in e for e in floor_errs
    ), floor_errs

    # 3. Провалы по группе Tier 1 (<95%), Tier 2 (<85%), Tier 3 (<70%) и overall (<90%).
    low_payload = {
        "files": {
            "app/backend.py": _entry(92, 100),
            "app/api/routes/users.py": _entry(80, 100),
            "app/config.py": _entry(60, 100),
        }
    }
    _, low_errs = check_coverage.evaluate_coverage(low_payload)
    for tag in ("Tier 1", "Tier 2", "Tier 3", "Overall app/"):
        assert any(tag in e for e in low_errs), (tag, low_errs)

    # 4. Неклассифицированный файл, битый JSON, пустые files, нет файла -> fail-closed.
    unclass_payload = {
        "files": {
            "app/backend.py": _entry(100, 100),
            "app/mystery_module.py": _entry(100, 100),
        }
    }
    _, unclass_errs = check_coverage.evaluate_coverage(unclass_payload)
    assert any("app/mystery_module.py" in e for e in unclass_errs), unclass_errs

    assert check_coverage.main([str(tmp_path / "missing.json")]) == 1
    cov_file.write_text("{broken", encoding="utf-8")
    assert check_coverage.main([str(cov_file)]) == 1
    cov_file.write_text(json.dumps({"files": {}}), encoding="utf-8")
    assert check_coverage.main([str(cov_file)]) == 1


def test_guard_approved_protected_head_protection_and_manifest_validation(
    tmp_path: Path,
) -> None:
    """`approved_protected.json` защищён от HEAD, валидирует SHA и пути."""
    _init_git_repo(tmp_path)
    _git(tmp_path, "branch", "-M", "main")
    srv = tmp_path / "server"
    (srv / "Makefile").write_text("help:\n\t@echo ok\n", encoding="utf-8")
    (srv / ".agents" / "skills").mkdir(parents=True)
    _git(tmp_path, "add", "server/Makefile")
    _git(tmp_path, "commit", "-q", "-m", "add makefile")
    _git(tmp_path, "checkout", "-q", "-b", "change-0912-prot")
    change_dir = _create_demo_change(tmp_path, "0912-prot", spec_required=False)
    _git(tmp_path, "add", "server/changes/0912-prot")
    _git(tmp_path, "commit", "-q", "-m", "add proposal")

    with pytest.raises(ValueError, match="Причина"):
        protected_approval.approve_protected_changes(
            tmp_path, "server/", "0912-prot", ["pyproject.toml"], "   "
        )
    with pytest.raises(ValueError, match="Не указан"):
        protected_approval.approve_protected_changes(
            tmp_path, "server/", "0912-prot", [], "Причина"
        )
    for bad_path in (
        "app/app.py",
        "quality/tests/test_quality_scripts.py",
        "../Makefile",
        ".agents/",
        ".agents/skills",
    ):
        with pytest.raises(ValueError):
            protected_approval.approve_protected_changes(
                tmp_path, "server/", "0912-prot", [bad_path], "Причина"
            )

    manifest = protected_approval.approve_protected_changes(
        tmp_path, "server/", "0912-prot", ["pyproject.toml"], "Настройка mypy"
    )
    (srv / "pyproject.toml").write_text("[tool.ruff]\nx = 1\n", encoding="utf-8")

    # Untracked (?) и staged (A) блокируются; после коммита — PASS.
    v_untr = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_protected.json" in v and "(?)" in v for v in v_untr)
    assert any("pyproject.toml" in v for v in v_untr)

    _git(tmp_path, "add", str(manifest))
    assert any(
        "approved_protected.json" in v and "(A)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "commit", "-q", "-m", "approve pyproject")
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Неодобренный защищённый файл по-прежнему блокируется.
    (srv / "Makefile").write_text("help:\n\t@echo hacked\n", encoding="utf-8")
    assert any(
        "Makefile" in v for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", "server/Makefile")

    # Правка и одиночное удаление approved_protected.json (WT и staged) блокируются.
    orig = manifest.read_text(encoding="utf-8")
    manifest.write_text(orig.replace("mypy", "подмена"), encoding="utf-8")
    assert any(
        "approved_protected.json" in v and "(M)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "add", str(manifest))
    manifest.write_text(orig, encoding="utf-8")
    assert any(
        "approved_protected.json" in v and "(M)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "reset", "-q", "HEAD", "--", str(manifest))

    manifest.unlink()
    assert any(
        "approved_protected.json" in v and "(D)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "checkout", "--", str(manifest))
    _git(tmp_path, "rm", "-q", "--cached", str(manifest))
    assert any(
        "approved_protected.json" in v and "(D)" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _git(tmp_path, "reset", "-q", "HEAD", "--", str(manifest))

    # Полное удаление папки задачи (rm -rf и git rm -rf) разрешено.
    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []
    _git(tmp_path, "checkout", "--", str(change_dir))
    _git(tmp_path, "rm", "-rq", str(change_dir))
    assert find_guard_violations(tmp_path, "server/", None) == []
    _git(tmp_path, "reset", "-q", "HEAD", "--", str(change_dir))
    _git(tmp_path, "checkout", "--", str(change_dir))

    # Битый SHA, null для существующего файла и не-null для отсутствующего -> блок.
    for bad_entry, needle in (
        (
            {
                "path": "pyproject.toml",
                "base_sha256": "0" * 64,
                "reason": "Устаревший хеш",
            },
            "base_sha256",
        ),
        (
            {
                "path": "pyproject.toml",
                "base_sha256": None,
                "reason": "Ложный null для существующего файла",
            },
            "уже существует на базе",
        ),
        (
            {
                "path": "quality/missing.py",
                "base_sha256": "a" * 64,
                "reason": "Хеш для отсутствующего файла",
            },
            "base_sha256",
        ),
    ):
        manifest.write_text(json.dumps({"entries": [bad_entry]}), encoding="utf-8")
        _git(tmp_path, "add", str(manifest))
        _git(tmp_path, "commit", "-q", "-m", "bad manifest case")
        v_bad = find_guard_violations(tmp_path, "server/", None)
        assert any(needle in v for v in v_bad), (needle, v_bad)


def test_guard_approved_protected_new_delete_rename_and_non_ascii(
    tmp_path: Path,
) -> None:
    """`approved_protected.json`: новый файл (null), удаление, rename и non-ASCII."""
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    (srv / "quality" / "old_mod.py").write_text("VAL = 1\n", encoding="utf-8")
    (srv / "quality" / "drop_me.py").write_text("DROP = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "server/quality")
    _git(tmp_path, "commit", "-q", "-m", "add quality mods")
    _git(tmp_path, "branch", "-M", "main")
    _git(tmp_path, "checkout", "-q", "-b", "change-0913-ops")
    _create_demo_change(tmp_path, "0913-ops", spec_required=False)
    _git(tmp_path, "add", "server/changes/0913-ops")
    _git(tmp_path, "commit", "-q", "-m", "add proposal")

    # 1. Новые защищённые файлы: quality/new_helper.py и app/conftest.py.
    new_q = srv / "quality" / "new_helper.py"
    new_c = srv / "app" / "conftest.py"
    new_q.write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    new_c.write_text("import pytest\n", encoding="utf-8")
    v_new = find_guard_violations(tmp_path, "server/", None)
    assert any("quality/new_helper.py" in v for v in v_new)
    assert any("app/conftest.py" in v for v in v_new)

    manifest = _commit_protected_approval(
        tmp_path,
        "0913-ops",
        ["quality/new_helper.py", "app/conftest.py"],
        reason="Новые защищённые модули",
    )
    parsed = protected_approval.parse_approved_protected_manifest(
        manifest.read_text(encoding="utf-8")
    )
    assert parsed["quality/new_helper.py"][0] is None
    assert parsed["app/conftest.py"][0] is None
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Запреты на подавления и skip сохраняются даже для одобренных защищённых файлов.
    new_q.write_text("x = 1  # noqa: F401\n", encoding="utf-8")
    assert any("noqa" in v for v in find_guard_violations(tmp_path, "server/", None))
    new_q.write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
    new_c.write_text("import pytest\npytest.skip('no')\n", encoding="utf-8")
    assert any(
        "skip/xfail" in v for v in find_guard_violations(tmp_path, "server/", None)
    )
    new_c.write_text("import pytest\n", encoding="utf-8")

    # 2. Удаление существующего защищённого файла.
    (srv / "quality" / "drop_me.py").unlink()
    assert any(
        "quality/drop_me.py" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _commit_protected_approval(
        tmp_path, "0913-ops", ["quality/drop_me.py"], reason="Удаление модуля"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 3. Переименование защищённого файла требует одобрения и old, и new.
    _git(tmp_path, "mv", "server/quality/old_mod.py", "server/quality/new_mod.py")
    v_ren0 = find_guard_violations(tmp_path, "server/", None)
    assert any("quality/old_mod.py" in v for v in v_ren0)
    assert any("quality/new_mod.py" in v for v in v_ren0)

    _commit_protected_approval(
        tmp_path, "0913-ops", ["quality/old_mod.py"], reason="Переименование (old)"
    )
    v_ren1 = find_guard_violations(tmp_path, "server/", None)
    assert not any("quality/old_mod.py" in v for v in v_ren1)
    assert any("quality/new_mod.py" in v for v in v_ren1)

    _commit_protected_approval(
        tmp_path, "0913-ops", ["quality/new_mod.py"], reason="Переименование (new)"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 4. Не-ASCII путь защищённого файла при core.quotepath=true.
    _git(tmp_path, "config", "core.quotepath", "true")
    ru_rule = srv / ".agents" / "правило.md"
    ru_rule.parent.mkdir(parents=True, exist_ok=True)
    ru_rule.write_text("# Правило\n", encoding="utf-8")
    assert any(
        ".agents/правило.md" in v
        for v in find_guard_violations(tmp_path, "server/", None)
    )
    _commit_protected_approval(
        tmp_path, "0913-ops", [".agents/правило.md"], reason="Новое правило"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_pyproject_coverage_config_no_conflict_and_includes_start() -> None:
    """`[tool.coverage.run]` не совмещает `source`/`include` и включает `start.py`."""
    import tomllib

    pyproject_path = quality_checks.SERVER_ROOT / "pyproject.toml"
    parsed: object = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    tool_cfg = parsed.get("tool")
    assert isinstance(tool_cfg, dict)
    cov_cfg = tool_cfg.get("coverage")
    assert isinstance(cov_cfg, dict)
    run_cfg = cov_cfg.get("run")
    assert isinstance(run_cfg, dict)

    # В coverage.py source/source_pkgs молча отбрасывает include (include-ignored).
    source_val = run_cfg.get("source")
    source_pkgs_val = run_cfg.get("source_pkgs")
    include_val = run_cfg.get("include")
    has_source = bool(source_val) or bool(source_pkgs_val)
    has_include = bool(include_val)
    assert not (has_source and has_include), (
        "В [tool.coverage.run] нельзя совмещать source/source_pkgs и include: "
        f"source={source_val!r}, source_pkgs={source_pkgs_val!r}, "
        f"include={include_val!r}"
    )
    assert (
        has_source
    ), "[tool.coverage.run] должен задавать source для учёта всех prod-модулей"

    sources: list[str] = []
    for raw in (source_val, source_pkgs_val):
        if isinstance(raw, list):
            sources.extend(item for item in raw if isinstance(item, str))
    assert "app" in sources, f"app отсутствует в source: {sources!r}"
    assert "start" in sources, f"start не входит в source: {sources!r}"

    # Тестовые файлы и conftest обязаны оставаться в omit, а не попадать в отчёт.
    omit_val = run_cfg.get("omit")
    assert isinstance(omit_val, list)
    assert "*/tests/*" in omit_val
    assert "app/conftest.py" in omit_val

    # start.py относится к Tier 3, тесты и conftest отклоняются (fail-closed).
    start_tier = check_coverage._classify_tier("start.py")
    assert start_tier is not None and start_tier.name == "Tier 3 (infra & entrypoints)"
    assert check_coverage._classify_tier("app/tests/test_backend.py") is None
    assert check_coverage._classify_tier("app/conftest.py") is None


def _load_importlinter_contracts() -> list[tuple[str, object, list[str]]]:
    """Загружает все forbidden-контракты `[tool.importlinter]` из `pyproject.toml`.

    Возвращает список кортежей `(name, ForbiddenContract, source_modules)` для
    синтетической проверки графа `grimp` без дублирования конфигурации в тесте.
    """
    import tomllib

    from importlinter import configuration as importlinter_configuration
    from importlinter.contracts.forbidden import ForbiddenContract

    importlinter_configuration.configure()

    pyproject_path = quality_checks.SERVER_ROOT / "pyproject.toml"
    parsed: object = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    tool_cfg = parsed.get("tool")
    assert isinstance(tool_cfg, dict)
    il_cfg = tool_cfg.get("importlinter")
    assert isinstance(il_cfg, dict)

    root_pkg = il_cfg.get("root_package")
    assert isinstance(root_pkg, str)
    include_ext = bool(il_cfg.get("include_external_packages", False))
    session_options: dict[str, object] = {
        "root_packages": [root_pkg],
        "include_external_packages": "True" if include_ext else "False",
    }

    raw_contracts = il_cfg.get("contracts")
    assert isinstance(raw_contracts, list) and raw_contracts

    contracts: list[tuple[str, object, list[str]]] = []
    for raw in raw_contracts:
        assert isinstance(raw, dict)
        assert raw.get("type") == "forbidden", raw
        name = raw.get("name")
        src_mods = raw.get("source_modules")
        fb_mods = raw.get("forbidden_modules")
        assert isinstance(name, str)
        assert isinstance(src_mods, list) and all(isinstance(x, str) for x in src_mods)
        assert isinstance(fb_mods, list) and all(isinstance(x, str) for x in fb_mods)
        allow_indirect = bool(raw.get("allow_indirect_imports", False))
        contract = ForbiddenContract(
            name=name,
            session_options=session_options,
            contract_options={
                "source_modules": list(src_mods),
                "forbidden_modules": list(fb_mods),
                "allow_indirect_imports": "true" if allow_indirect else "false",
            },
        )
        contracts.append((name, contract, list(src_mods)))
    return contracts


@pytest.fixture(scope="module")
def _app_importlinter_fixture() -> tuple[object, list[tuple[str, object, list[str]]]]:
    """Строит чистый граф `grimp` для `app` и контракты из `pyproject.toml` один раз."""
    import grimp

    graph = grimp.build_graph("app", include_external_packages=True, cache_dir=None)
    contracts = _load_importlinter_contracts()
    return graph, contracts


def test_import_linter_contracts_cover_prod_modules_and_pass_clean_graph(
    _app_importlinter_fixture: tuple[object, list[tuple[str, object, list[str]]]],
) -> None:
    """Чистый граф `app/` проходит все контракты, и все не-entrypoint модули покрыты."""
    import grimp
    from importlinter.contracts.forbidden import ForbiddenContract

    raw_graph, contracts = _app_importlinter_fixture
    assert isinstance(raw_graph, grimp.ImportGraph)

    for name, raw_contract, _ in contracts:
        assert isinstance(raw_contract, ForbiddenContract)
        result = raw_contract.check(raw_graph, verbose=False)
        assert (
            result.kept
        ), f"Контракт {name!r} нарушен на чистом графе: {result.metadata}"

    # Единственные модули вне source_modules — корневые пакеты-пространства имён и
    # верхнеуровневые точки сборки WSGI/регистрации маршрутов.
    entrypoint_exclusions = frozenset({"app", "app.api", "app.api.api", "app.api.wsgi"})
    prod_modules = sorted(
        m
        for m in raw_graph.modules
        if m.startswith("app") and ".tests" not in m and m != "app.conftest"
    )
    covered: set[str] = set()
    for _, _, source_modules in contracts:
        for src in source_modules:
            for mod in prod_modules:
                if mod == src or mod.startswith(f"{src}."):
                    covered.add(mod)

    uncovered = [
        mod
        for mod in prod_modules
        if mod not in covered and mod not in entrypoint_exclusions
    ]
    assert uncovered == [], (
        "Обнаружены prod-модули вне source_modules контрактов import-linter: "
        f"{uncovered!r}"
    )


@pytest.mark.parametrize(
    ("importer", "imported"),
    [
        # 1. app.api.schemas.* -> HTTP-фреймворк, SQLAlchemy, backend, routes, shared
        ("app.api.schemas.users", "flask"),
        ("app.api.schemas.users", "werkzeug"),
        ("app.api.schemas.users", "flask_cors"),
        ("app.api.schemas.users", "sqlalchemy"),
        ("app.api.schemas.users", "app.backend"),
        ("app.api.schemas.users", "app.api.routes.users"),
        ("app.api.schemas.users", "app.api.shared"),
        # 2. app.api.validation -> ORM, SQLAlchemy, backend, routes, shared, flask_cors
        ("app.api.validation", "app.db.scheme.user"),
        ("app.api.validation", "sqlalchemy"),
        ("app.api.validation", "app.backend"),
        ("app.api.validation", "app.api.routes.users"),
        ("app.api.validation", "app.api.shared"),
        ("app.api.validation", "flask_cors"),
        # 3. app.api.openapi и app.api.shared
        ("app.api.openapi", "flask"),
        ("app.api.openapi", "werkzeug"),
        ("app.api.openapi", "flask_cors"),
        ("app.api.openapi", "sqlalchemy"),
        ("app.api.openapi", "app.backend"),
        ("app.api.openapi", "app.api.routes.users"),
        ("app.api.openapi", "app.api.shared"),
        ("app.api.shared", "app.backend"),
        ("app.api.shared", "app.api.routes.users"),
        # 4. app.db.scheme -> config, request_status, werkzeug, flask_cors, pydantic
        ("app.db.scheme.user", "app.config"),
        ("app.db.scheme.user", "app.request_status"),
        ("app.db.scheme.user", "werkzeug"),
        ("app.db.scheme.user", "flask_cors"),
        ("app.db.scheme.user", "pydantic"),
        # 5. core (C1/C2), app.db и app.backend -> werkzeug, flask_cors, pydantic
        ("app.config", "flask_cors"),
        ("app.config", "pydantic"),
        ("app.request_status", "flask_cors"),
        ("app.request_status", "pydantic"),
        ("app.log", "flask_cors"),
        ("app.log", "pydantic"),
        ("app.db.article", "werkzeug"),
        ("app.db.article", "flask_cors"),
        ("app.db.article", "pydantic"),
        ("app.backend", "werkzeug"),
        ("app.backend", "flask_cors"),
        ("app.backend", "pydantic"),
        # 6. app.api.routes -> внутренние хелперы app.db.init_db и app.db.rows
        ("app.api.routes.users", "app.db.init_db"),
        ("app.api.routes.users", "app.db.rows"),
    ],
)
def test_import_linter_contracts_reject_forbidden_edges(
    _app_importlinter_fixture: tuple[object, list[tuple[str, object, list[str]]]],
    importer: str,
    imported: str,
) -> None:
    """Синтетический граф `grimp`: каждый из 6 классов запрещённых рёбер отклонён."""
    import grimp
    from importlinter.contracts.forbidden import ForbiddenContract

    raw_graph, contracts = _app_importlinter_fixture
    assert isinstance(raw_graph, grimp.ImportGraph)
    assert not raw_graph.direct_import_exists(
        importer=importer, imported=imported
    ), f"Ребро {importer} -> {imported} уже присутствует в реальном графе"

    raw_graph.add_import(importer=importer, imported=imported)
    try:
        rejected_by = [
            name
            for name, raw_contract, _ in contracts
            if isinstance(raw_contract, ForbiddenContract)
            and not raw_contract.check(raw_graph, verbose=False).kept
        ]
    finally:
        raw_graph.remove_import(importer=importer, imported=imported)

    assert rejected_by, (
        f"Ни один контракт import-linter в pyproject.toml не отклонил запрещённое "
        f"ребро {importer} -> {imported} (все вернули kept=True)"
    )
