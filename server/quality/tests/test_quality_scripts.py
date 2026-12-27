"""
Unit-тесты для скриптов Quality Gate (guard, quality_checks, cycle_check, quality_gate).
Проверяют как позитивные сценарии, так и негативные/граничные случаи без моков.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import audit_prep
import cycle_check
import pytest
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

from guard import (
    classify_test_category,
    find_guard_violations,
    is_existing_test_file,
    is_protected_file,
    is_protected_test_file,
)


def _init_git_repo(root: Path) -> None:
    """Создаёт временный git-репозиторий с базовой структурой `server/`.

    Args:
        root: корень временного репозитория.

    Returns:
        None
    """
    srv = root / "server"
    (srv / "quality").mkdir(parents=True)
    (srv / "src").mkdir()
    (srv / "tests" / "routes").mkdir(parents=True)
    (root / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (srv / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
    (srv / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (srv / "tests" / "routes" / "test_demo.py").write_text(
        "def test_ok() -> None:\n    assert True\n", encoding="utf-8"
    )
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "t@t.com"],
        ["git", "config", "user.name", "Tester"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "init"],
    ):
        subprocess.run(cmd, cwd=root, check=True)


def test_guard_allows_new_src_and_appending_new_test(tmp_path: Path) -> None:
    """Guard пропускает новый модуль в src/ и дописывание нового теста."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / "src" / "new_mod.py").write_text("y = 2\n", encoding="utf-8")
    demo = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo.write_text(
        demo.read_text(encoding="utf-8")
        + "\ndef test_second() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_guard_allows_new_staged_and_edited_test(tmp_path: Path) -> None:
    """Новый тест, добавленный в индекс и затем доправленный, не считается старым."""
    _init_git_repo(tmp_path)
    new_test = tmp_path / "server" / "tests" / "routes" / "test_brand_new.py"
    new_test.write_text("def test_one() -> None:\n    assert True\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "server/tests/routes/test_brand_new.py"],
        cwd=tmp_path,
        check=True,
    )
    new_test.write_text(
        "def test_one() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_guard_blocks_staged_only_index_bypass_and_new_conftest(
    tmp_path: Path,
) -> None:
    """Staged-правка с откатом working tree и новый conftest.py блокируются."""
    _init_git_repo(tmp_path)
    cfg = tmp_path / "server" / "pyproject.toml"
    cfg.write_text("[tool.ruff]\nline-length = 120\n", encoding="utf-8")
    subprocess.run(["git", "add", "server/pyproject.toml"], cwd=tmp_path, check=True)
    # Откатываем только working tree, оставляя изменение в индексе.
    subprocess.run(
        ["git", "checkout", "--", "server/pyproject.toml"], cwd=tmp_path, check=True
    )

    sub_conftest = tmp_path / "server" / "tests" / "routes" / "conftest.py"
    sub_conftest.write_text("import pytest\n", encoding="utf-8")

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("pyproject.toml" in v for v in violations)
    assert any("tests/routes/conftest.py" in v for v in violations)


def test_guard_blocks_protected_config_rename_and_skips(tmp_path: Path) -> None:
    """Блокируются правка конфига, skip в старом/новом тесте и переименование R."""
    _init_git_repo(tmp_path)
    demo = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert False\n",
        encoding="utf-8",
    )
    new_test = tmp_path / "server" / "tests" / "routes" / "test_new_skip.py"
    new_test.write_text("import pytest\npytest.importorskip('foo')\n", encoding="utf-8")
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("skip/xfail" in v for v in violations)
    assert any("test_new_skip.py" in v for v in violations)
    assert any("изменена или удалена строка защищённого теста" in v for v in violations)

    # Проверяем удаление/переименование теста и работу при --base HEAD.
    demo.unlink()
    violations_base = find_guard_violations(tmp_path, "server/", "HEAD")
    assert any("Удалён защищённый тест" in v for v in violations_base)


def test_guard_cli_override_flags(tmp_path: Path) -> None:
    """Проверяет отказ от ALLOW_PROTECTED_CHANGES и работу ALLOW_PROTECTED_PATHS."""
    _init_git_repo(tmp_path)
    guard_copy = _copy_guard_scripts(tmp_path)
    (tmp_path / "server" / "pyproject.toml").write_text("x = 1\n", encoding="utf-8")

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "ALLOW_PROTECTED_CHANGES",
            "ALLOW_PROTECTED_PATHS",
            "ALLOW_TEST_CHANGES_PATHS",
        )
    }
    blocked = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert blocked.returncode == 1

    old_env = dict(clean_env, ALLOW_PROTECTED_CHANGES="1")
    old_rejected = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=old_env,
        check=False,
    )
    assert old_rejected.returncode == 1
    assert "ALLOW_PROTECTED_PATHS" in old_rejected.stderr

    by_flag = subprocess.run(
        [sys.executable, str(guard_copy), "--allow-protected-path", "pyproject.toml"],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert by_flag.returncode == 0

    env = dict(clean_env, ALLOW_PROTECTED_PATHS="server/pyproject.toml")
    by_env = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert by_env.returncode == 0


def test_guard_path_classifiers() -> None:
    """Проверяет классификаторы защищённых путей и тестовых файлов."""
    assert is_protected_file("pyproject.toml")
    assert is_protected_file("quality/guard.py")
    assert is_protected_file("tests/routes/conftest.py")
    assert not is_protected_file("src/backend.py")
    assert is_existing_test_file("tests/routes/test_users.py")
    assert is_existing_test_file("src/db/tests/test_user.py")
    assert not is_existing_test_file("src/db/user.py")


def test_suppression_patterns_and_tokenizer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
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

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (tmp_path / "start.py").write_text('s = "# noqa"\n', encoding="utf-8")
    (src_dir / "mod.py").write_text(
        "# mypy: disallow-untyped-defs=False\nx = 1\n", encoding="utf-8"
    )
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    findings = collect_suppression_findings()
    assert len(findings) == 1
    assert findings[0].file == "src/mod.py"
    assert findings[0].code == "mypy-ignore"


def test_cycle_detection_under_tests_parent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверка циклов работает, даже если путь содержит папку `tests`."""
    repo_root = tmp_path / "tests" / "repo" / "server"
    src_pkg = repo_root / "src" / "pkg"
    src_pkg.mkdir(parents=True)
    (repo_root / "start.py").write_text("x = 1\n", encoding="utf-8")
    (repo_root / "src" / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "a.py").write_text("from . import b\n", encoding="utf-8")
    (src_pkg / "b.py").write_text("from src.pkg import a\n", encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", repo_root)

    cycles = cycle_check.find_import_cycles()
    assert len(cycles) >= 1
    assert any("src.pkg.a" in c and "src.pkg.b" in c for c in cycles)


def test_quality_gate_zero_tolerance(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Quality Gate падает при любой находке и возвращает 0 при чистом прогоне."""
    monkeypatch.setattr(quality_gate, "check_strict_tools", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_ruff_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_mypy_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_vulture_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_suppression_findings", list)

    assert quality_gate.main() == 0
    assert "QUALITY GATE PASSED" in capsys.readouterr().out

    monkeypatch.setattr(
        quality_gate,
        "collect_ruff_findings",
        lambda _py: [Finding("src/a.py", "F401", "src/a.py:1 [F401] unused")],
    )
    assert quality_gate.main() == 1
    err = capsys.readouterr().err
    assert "QUALITY GATE FAILED" in err
    assert "[ruff] src/a.py:1 [F401] unused" in err


def test_guard_blocks_diff_suppressions_and_arch_invariants(tmp_path: Path) -> None:
    """Guard блокирует новые директивы подавления в diff и правки ARCH_INVARIANTS.md."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / "ARCH_INVARIANTS.md").write_text(
        "# rules\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "add", "server/ARCH_INVARIANTS.md"], cwd=tmp_path, check=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "add arch invariants"], cwd=tmp_path, check=True
    )

    (tmp_path / "server" / "ARCH_INVARIANTS.md").write_text(
        "# modified\n", encoding="utf-8"
    )
    (tmp_path / "server" / "src" / "app.py").write_text(
        "x = 1  # noqa: F401\ny = 2  # type: ignore[arg-type]\n", encoding="utf-8"
    )
    (tmp_path / "server" / "src" / "new_sup.py").write_text(
        "z = 3  # pylint: disable=unused-variable\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("ARCH_INVARIANTS.md" in v for v in violations)
    assert any("noqa" in v and "src/app.py" in v for v in violations)
    assert any("type-ignore" in v and "src/app.py" in v for v in violations)
    assert any("pylint-disable" in v and "src/new_sup.py" in v for v in violations)


def test_guard_blocks_mock_theater_and_allows_marked_external_mocks(
    tmp_path: Path,
) -> None:
    """Блокируются моки внутренних модулей и внешние моки без маркера."""
    _init_git_repo(tmp_path)
    tests_dir = tmp_path / "server" / "tests" / "routes"

    # 1. Внутренний мок — безусловно запрещён, даже с маркером # external-api-mock:
    (tests_dir / "test_internal_mock.py").write_text(
        "from unittest.mock import patch\n"
        "def test_bad() -> None:\n"
        "    # external-api-mock: попытка обойти запрет\n"
        "    with patch('src.db.user.get_user'):\n"
        "        assert True\n",
        encoding="utf-8",
    )

    # 2. Внешний мок без маркера — запрещён.
    (tests_dir / "test_unmarked_ext.py").write_text(
        "from unittest.mock import patch\n"
        "def test_ext_bad() -> None:\n"
        "    with patch('requests.get'):\n"
        "        assert True\n",
        encoding="utf-8",
    )

    # 3. Внешний мок с маркером и не-мок monkeypatch.chdir — разрешены.
    (tests_dir / "test_valid_ext.py").write_text(
        "from unittest.mock import patch\n"
        "def test_ext_ok(tmp_path, monkeypatch) -> None:\n"
        "    monkeypatch.chdir(tmp_path)\n"
        "    # external-api-mock: внешний платёжный шлюз\n"
        "    with patch('requests.post'):\n"
        "        assert True\n",
        encoding="utf-8",
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("test_internal_mock.py" in v for v in violations)
    assert any("test_unmarked_ext.py" in v for v in violations)
    assert not any("test_valid_ext.py" in v for v in violations)


def test_guard_directory_boundaries(
    tmp_path: Path,
) -> None:
    """Разрешены server/ и decisions/; корневой issues/ и client/ запрещены."""
    _init_git_repo(tmp_path)
    (tmp_path / "decisions").mkdir()
    (tmp_path / "decisions" / "0001.md").write_text("# ADR\n", encoding="utf-8")
    (tmp_path / "server" / "changes" / "0001-demo").mkdir(parents=True)
    (tmp_path / "server" / "changes" / "0001-demo" / "proposal.md").write_text(
        "# Server change\n", encoding="utf-8"
    )
    (tmp_path / "server" / "docs").mkdir(parents=True)
    (tmp_path / "server" / "docs" / "REJECT_LOG.md").write_text(
        "# Log\n", encoding="utf-8"
    )
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "0002.md").write_text("# Root issue\n", encoding="utf-8")
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "app.ts").write_text("const x = 1;\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add dirs"], cwd=tmp_path, check=True)

    # Правка в decisions/, server/changes/ и server/docs/REJECT_LOG.md разрешена.
    (tmp_path / "decisions" / "0001.md").write_text("# ADR updated\n", encoding="utf-8")
    (tmp_path / "server" / "changes" / "0001-demo" / "proposal.md").write_text(
        "# Server change updated\n", encoding="utf-8"
    )
    (tmp_path / "server" / "docs" / "REJECT_LOG.md").write_text(
        "# Log updated\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Правка в корневом issues/ блокируется.
    (tmp_path / "issues" / "0002.md").write_text(
        "# Root issue updated\n", encoding="utf-8"
    )
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("issues/0002.md" in v for v in violations)

    # Правка в client/ блокируется.
    (tmp_path / "client" / "app.ts").write_text("const x = 2;\n", encoding="utf-8")
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("client/app.ts" in v for v in violations)


def test_collect_missing_route_tests_detects_gap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет выявление api_<method>_<type> без парного test_<method>_<type>."""
    routes_dir = tmp_path / "src" / "api" / "routes"
    e2e_dir = tmp_path / "tests" / "spec" / "routes"
    routes_dir.mkdir(parents=True)
    e2e_dir.mkdir(parents=True)
    (routes_dir / "demo.py").write_text(
        "def api_demo_get() -> None:\n    pass\n"
        "def api_demo_post() -> None:\n    pass\n",
        encoding="utf-8",
    )
    (e2e_dir / "test_demo.py").write_text(
        "def test_demo_get() -> None:\n    pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    missing = quality_checks.collect_missing_route_tests()
    assert missing == [
        "src/api/routes/demo.py: api_demo_post -> "
        "нет test_demo_post в tests/spec/routes/test_demo.py"
    ]


def test_guard_blocks_mock_bypass_variants(
    tmp_path: Path,
) -> None:
    """Ловит patch.object/kwarg/алиас/a.b.c."""
    _init_git_repo(tmp_path)
    tests_dir = tmp_path / "server" / "tests" / "routes"
    (tests_dir / "test_bypass_variants.py").write_text(
        "import unittest.mock\n"
        "from unittest.mock import patch as p\n"
        "from src.api import shared\n"
        "def test_variants(monkeypatch) -> None:\n"
        "    # external-api-mock: обход 1\n"
        "    with unittest.mock.patch.object(shared, 'x'): pass\n"
        "    # external-api-mock: обход 2\n"
        "    with p(target='src.backend.fn'): pass\n"
        "    # external-api-mock: обход 3\n"
        "    monkeypatch.setattr(shared.app.config, 'DEBUG', True)\n",
        encoding="utf-8",
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    mock_hits = [v for v in violations if "test_bypass_variants.py" in v]
    assert len(mock_hits) == 3


def test_audit_prep_snapshot_and_ruff_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет генерацию audit_snapshot (без 300/400 и REJECT_LOG) и сбой ruff."""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)

    snap = audit_prep.build_audit_snapshot(sys.executable)
    assert "C901 > 15" in snap
    assert "REJECT_LOG" not in snap
    assert "300 / 400" not in snap

    # Негативный сценарий: сбой ruff должен поднимать RuntimeError, а не молчать.
    def _fail_ruff(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 2, "", "boom")

    monkeypatch.setattr(audit_prep, "run_tool", _fail_ruff)
    with pytest.raises(RuntimeError, match="ruff C901 failed"):
        audit_prep._collect_c901_functions(sys.executable)


def test_guard_blocks_relative_import_patch_multiple_and_staged_new_test(
    tmp_path: Path,
) -> None:
    """Ловит относительные импорты в src/, patch.multiple и staged-only новый тест."""
    _init_git_repo(tmp_path)
    unit_dir = tmp_path / "server" / "src" / "db" / "tests"
    unit_dir.mkdir(parents=True)
    (unit_dir / "test_rel.py").write_text(
        "from unittest.mock import patch\n"
        "from .. import user\n"
        "def test_rel() -> None:\n"
        "    # external-api-mock: обход через относительный импорт\n"
        "    with patch.multiple(user, x=1):\n"
        "        assert True\n",
        encoding="utf-8",
    )

    staged_test = tmp_path / "server" / "tests" / "routes" / "test_staged_bad.py"
    staged_test.write_text(
        "from unittest.mock import patch\n"
        "def test_bad() -> None:\n"
        "    with patch('requests.get'):  # noqa: F401\n"
        "        assert True\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "add", "server/tests/routes/test_staged_bad.py"],
        cwd=tmp_path,
        check=True,
    )
    staged_test.write_text(
        "def test_bad() -> None:\n    assert True\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("test_rel.py" in v for v in violations)
    assert any(
        "test_staged_bad.py" in v and "Немаркированный мок" in v for v in violations
    )
    assert any("test_staged_bad.py" in v and "noqa" in v for v in violations)


def test_audit_prep_duplicates_without_docstring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Поиск дублей игнорирует разные докстринги и корректно собирает ADR и пакеты."""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "deployment").mkdir()
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "deployment" / "requirements.txt").write_text(
        "Flask\nunused_fake_pkg\n", encoding="utf-8"
    )
    (tmp_path / "decisions" / "0001-demo.md").write_text(
        "title: Demo\nstatus: accepted\n", encoding="utf-8"
    )
    (tmp_path / "src" / "dups.py").write_text(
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
    assert "Дубль AST" in snap and "fn_a" in snap and "fn_b" in snap
    assert "`unused_fake_pkg` не найден в импортах" in snap
    assert "`0001-demo.md` | Demo | accepted" in snap


def _copy_guard_scripts(tmp_path: Path) -> Path:
    """Копирует актуальные скрипты guard во временный репозиторий и коммитит их."""
    for script_name in (
        "guard.py",
        "guard_checks.py",
        "guard_git.py",
        "quality_checks.py",
        "spec_guard.py",
        "test_approval.py",
    ):
        src_file = Path(quality_checks.SERVER_ROOT / "quality" / script_name)
        dst = tmp_path / "server" / "quality" / script_name
        dst.write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["git", "add", "server/quality"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add guard scripts"], cwd=tmp_path, check=True
    )
    return tmp_path / "server" / "quality" / "guard.py"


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
    subprocess.run(
        ["git", "add", f"server/changes/{slug}"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", f"approve tests for {slug}"],
        cwd=tmp_path,
        check=True,
    )
    return manifest


def test_guard_granular_allowlist_does_not_bypass_tests_or_suppressions(
    tmp_path: Path,
) -> None:
    """ALLOW_PROTECTED_PATHS не отключает проверки тестов, подавлений и границ."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / "Makefile").write_text(
        "help:\n\t@echo ok\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "server/Makefile"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add makefile"], cwd=tmp_path, check=True
    )

    guard_copy = _copy_guard_scripts(tmp_path)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "ALLOW_PROTECTED_CHANGES",
            "ALLOW_PROTECTED_PATHS",
            "ALLOW_TEST_CHANGES_PATHS",
        )
    }
    env = dict(clean_env, ALLOW_PROTECTED_PATHS="server/Makefile")

    # 1. Правка Makefile + правка старого теста -> блок.
    (tmp_path / "server" / "Makefile").write_text(
        "help:\n\t@echo changed\n", encoding="utf-8"
    )
    demo_test = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 2\n", encoding="utf-8"
    )
    proc_test = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_test.returncode == 1
    assert "test_demo.py" in proc_test.stderr

    # 2. Откатываем тест, добавляем директиву подавления ruff в src/ -> блок.
    subprocess.run(
        ["git", "checkout", "--", "server/tests/routes/test_demo.py"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / "server" / "src" / "app.py").write_text(
        "x = 1  # noqa: F401\n", encoding="utf-8"
    )
    proc_noqa = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_noqa.returncode == 1
    assert "noqa" in proc_noqa.stderr

    # 3. Откатываем src/, добавляем файл в client/ -> блок.
    subprocess.run(
        ["git", "checkout", "--", "server/src/app.py"], cwd=tmp_path, check=True
    )
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "x.js").write_text("console.log(1);\n", encoding="utf-8")
    proc_client = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_client.returncode == 1
    assert "client/x.js" in proc_client.stderr

    # 4. Удаляем client/, добавляем мок src.db в новый тест -> блок.
    (tmp_path / "client" / "x.js").unlink()
    (tmp_path / "server" / "tests" / "routes" / "test_mock.py").write_text(
        "from unittest.mock import patch\n"
        "def test_m() -> None:\n"
        "    # external-api-mock: попытка обойти\n"
        "    with patch('src.db.user.get_user'):\n"
        "        assert True\n",
        encoding="utf-8",
    )
    proc_mock = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_mock.returncode == 1
    assert "src.db.user.get_user" in proc_mock.stderr


def test_guard_allow_test_changes_blocks_skips_and_configs(tmp_path: Path) -> None:
    """approved_tests.json разрешает правку теста, но блокирует skip/конфиги;
    старый env ALLOW_TEST_CHANGES_PATHS отклонён.
    """
    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    guard_copy = _copy_guard_scripts(tmp_path)
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0901-demo"], cwd=tmp_path, check=True
    )
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "ALLOW_PROTECTED_CHANGES",
            "ALLOW_PROTECTED_PATHS",
            "ALLOW_TEST_CHANGES_PATHS",
        )
    }

    # Старый env-флаг ALLOW_TEST_CHANGES_PATHS больше не работает (fail-closed).
    legacy_env = dict(
        clean_env, ALLOW_TEST_CHANGES_PATHS="server/tests/routes/test_demo.py"
    )
    legacy_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=legacy_env,
        check=False,
    )
    assert legacy_proc.returncode == 1
    assert "approve-test-change" in legacy_proc.stderr

    # Закоммиченное одобрение разрешает правку указанного защищённого теста.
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
    ok_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr

    # Добавление skip в том же разрешённом тесте всё равно блокируется.
    demo_test.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    skip_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert skip_proc.returncode == 1
    assert "skip/xfail" in skip_proc.stderr

    # Правка конфига не разрешается через approved_tests.json.
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8"
    )
    (tmp_path / "server" / "pyproject.toml").write_text("x = 2\n", encoding="utf-8")
    cfg_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert cfg_proc.returncode == 1
    assert "pyproject.toml" in cfg_proc.stderr


def test_guard_merge_base_catches_intermediate_commit(tmp_path: Path) -> None:
    """На feature-ветке от main промежуточные коммиты ловятся через merge-base."""
    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "checkout", "-q", "-b", "issue-999-test"], cwd=tmp_path, check=True
    )

    # Промежуточный коммит с тремя нарушениями.
    (tmp_path / "server" / "pyproject.toml").write_text("x = 99\n", encoding="utf-8")
    (tmp_path / "server" / "tests" / "routes" / "test_demo.py").write_text(
        "def test_ok() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    (tmp_path / "server" / "src" / "app.py").write_text(
        "x = 1  # noqa: F401\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "bad intermediate"], cwd=tmp_path, check=True
    )

    # Второй чистый коммит.
    (tmp_path / "server" / "src" / "clean.py").write_text("y = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "server/src/clean.py"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "clean second"], cwd=tmp_path, check=True
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("pyproject.toml" in v for v in violations)
    assert any("test_demo.py" in v for v in violations)
    assert any("noqa" in v for v in violations)


def test_guard_allows_change_folder_removal(tmp_path: Path) -> None:
    """Удаление закрытой папки задачи в server/changes/ разрешено."""
    _init_git_repo(tmp_path)
    change_dir = tmp_path / "server" / "changes" / "0001-demo"
    change_dir.mkdir(parents=True)
    (change_dir / "proposal.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add change"], cwd=tmp_path, check=True
    )

    subprocess.run(
        ["git", "rm", "-rq", "server/changes/0001-demo"],
        cwd=tmp_path,
        check=True,
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_guard_dot_paths_and_rename_bypass(
    tmp_path: Path,
) -> None:
    """Dot-пути и rename теста с skip/моком проверяются корректно."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add gitignore"],
        cwd=tmp_path,
        check=True,
    )
    guard_copy = _copy_guard_scripts(tmp_path)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "ALLOW_PROTECTED_CHANGES",
            "ALLOW_PROTECTED_PATHS",
            "ALLOW_TEST_CHANGES_PATHS",
        )
    }

    # 1. Dot-путь .gitignore в ALLOW_PROTECTED_PATHS не должен терять ведущую точку.
    (tmp_path / "server" / ".gitignore").write_text(
        "__pycache__/\n*.log\n", encoding="utf-8"
    )
    dot_ok = subprocess.run(
        [sys.executable, str(guard_copy), "--allow-protected-path", ".gitignore"],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert dot_ok.returncode == 0
    subprocess.run(
        ["git", "checkout", "--", "server/.gitignore"], cwd=tmp_path, check=True
    )

    # 2. Переименование теста (R) с approved_tests.json не обходит skip и моки.
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0902-rename"], cwd=tmp_path, check=True
    )
    _commit_test_approval(
        tmp_path,
        "0902-rename",
        ["tests/routes/test_demo.py"],
        reason="Переименование теста",
    )
    subprocess.run(
        [
            "git",
            "mv",
            "server/tests/routes/test_demo.py",
            "server/tests/routes/test_renamed.py",
        ],
        cwd=tmp_path,
        check=True,
    )
    renamed = tmp_path / "server" / "tests" / "routes" / "test_renamed.py"
    renamed.write_text(
        "import pytest\nfrom unittest.mock import patch\n"
        "@pytest.mark.skip\ndef test_ok() -> None:\n"
        "    with patch('src.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    ren_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert ren_proc.returncode == 1
    assert "skip/xfail" in ren_proc.stderr
    assert "src.db.user.get_user" in ren_proc.stderr


def test_guard_allows_requests_patch_and_blocks_mock_patch(tmp_path: Path) -> None:
    """`requests.patch(...)` разрешён, а `*.patch` из mock-библиотек — запрещён."""
    _init_git_repo(tmp_path)
    tests_dir = tmp_path / "server" / "tests" / "routes"

    (tests_dir / "test_http_patch.py").write_text(
        "import requests\n"
        "def test_ok() -> None:\n"
        "    requests.patch('http://127.0.0.1:5000/users/me', json={}, timeout=10)\n",
        encoding="utf-8",
    )
    (tests_dir / "test_mock_patch.py").write_text(
        "import unittest.mock\n"
        "import unittest.mock as um\n"
        "import unittest as u\n"
        "from unittest import mock\n"
        "from unittest import mock as um_alias\n"
        "import mock as m_alias\n"
        "def test_bad(mocker) -> None:\n"
        "    unittest.mock.patch('src.db.user.get_user')\n"
        "    um.patch('requests.get')\n"
        "    u.mock.patch('src.db.user.get_user')\n"
        "    mock.patch('requests.post')\n"
        "    um_alias.patch('requests.get')\n"
        "    m_alias.patch('requests.put')\n"
        "    mocker.patch('requests.delete')\n",
        encoding="utf-8",
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    assert not any("test_http_patch.py" in v for v in violations), violations
    mock_violations = [v for v in violations if "test_mock_patch.py" in v]
    assert len(mock_violations) == 7, mock_violations


def test_openapi_spec_is_independent_of_hash_seed() -> None:
    """Проверяет побайтовый детерминизм openapi.json при разных PYTHONHASHSEED."""
    import importlib

    importlib.import_module("src.api.api")
    from src.api import openapi

    expected = openapi.render_openapi_json()
    server_root = quality_checks.SERVER_ROOT
    script = (
        "import importlib; importlib.import_module('src.api.api'); "
        "from src.api import openapi; "
        "from src.api.registry import RouteContract; "
        "from src.request_status import ErrorType; "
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
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=str(server_root))
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=server_root,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout == expected, f"Расхождение при PYTHONHASHSEED={seed}"


def test_guard_checks_all_test_helper_modules(tmp_path: Path) -> None:
    """Guard проверяет все .py в tests/ и src/**/tests/ на моки, skip и правки."""
    for expected_true in (
        "tests/spec/routes/utils.py",
        "tests/spec/routes/sub/helper.py",
        "src/db/tests/helpers.py",
        "src/tests/sub/utils.py",
        "src/conftest.py",
        "src/db/conftest.py",
        "quality/tests/test_quality_scripts.py",
    ):
        assert is_existing_test_file(expected_true), expected_true
    for expected_false in (
        "src/tests_utils.py",
        "tests_extra/utils.py",
        "tests/README.md",
        "quality/guard.py",
    ):
        assert not is_existing_test_file(expected_false), expected_false

    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    srv = tmp_path / "server"

    bad_helper = srv / "tests" / "routes" / "utils.py"
    bad_helper.write_text(
        'from unittest.mock import patch\npatch("src.db.user.get_user")\n',
        encoding="utf-8",
    )
    violations_mock = find_guard_violations(tmp_path, "server/", None)
    assert any("tests/routes/utils.py" in v for v in violations_mock), violations_mock

    unit_helper = srv / "src" / "db" / "tests" / "helpers.py"
    unit_helper.parent.mkdir(parents=True, exist_ok=True)
    unit_helper.write_text('import pytest\npytest.skip("nope")\n', encoding="utf-8")
    violations_skip = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "src/db/tests/helpers.py" in v and "skip/xfail" in v for v in violations_skip
    ), violations_skip

    bad_helper.unlink()
    unit_helper.unlink()

    clean_helper = srv / "tests" / "routes" / "clean_utils.py"
    clean_helper.write_text(
        'def make_name() -> str:\n    return "ok"\n', encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    subprocess.run(
        ["git", "add", "server/tests/routes/clean_utils.py"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "add clean helper"],
        cwd=tmp_path,
        check=True,
    )

    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0903-helper"], cwd=tmp_path, check=True
    )
    clean_helper.write_text(
        'def make_name() -> str:\n    return "changed"\n', encoding="utf-8"
    )
    violations_edit = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "изменена или удалена строка защищённого теста" in v
        and "tests/routes/clean_utils.py" in v
        for v in violations_edit
    ), violations_edit

    _commit_test_approval(
        tmp_path,
        "0903-helper",
        ["tests/routes/clean_utils.py"],
        reason="Обновление вспомогательного модуля",
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_src_conftest_excluded_from_prod_checks_and_cycles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """src/conftest.py исключён из прод-проверок, но не из подавлений."""
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True)
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "mod.py").write_text("from src import conftest\n", encoding="utf-8")
    conftest_path = src_dir / "conftest.py"
    conftest_path.write_text(
        "from src import mod\nx = 1  # noqa\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", tmp_path)

    prod_files = quality_checks.iter_source_files(include_tests=False)
    all_files = quality_checks.iter_source_files(include_tests=True)
    assert conftest_path not in prod_files
    assert conftest_path in all_files

    assert cycle_check.find_import_cycles() == []

    suppressions = collect_suppression_findings()
    assert any(f.file == "src/conftest.py" for f in suppressions), suppressions


def test_collect_mypy_checks_quality_dir_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`collect_mypy_findings` гоняет `src`/`start.py`/`tests` и отдельно `quality`."""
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
        ["src", "start.py", "tests", "deployment/scoped_env.py"],
        ["quality"],
    ]
    assert findings == [
        Finding(
            "quality/audit_prep.py",
            "assignment",
            "quality/audit_prep.py:10 [assignment] Incompatible types",
        )
    ]


def test_quality_gate_fails_on_e2e_mypy_error_and_passes_when_fixed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Quality Gate проверяет `tests/` реальным mypy и передаёт диагностику в отказ."""
    (tmp_path / "pyproject.toml").write_text(
        "[tool.mypy]\n"
        'python_version = "3.12"\n'
        "strict = true\n"
        "disallow_any_explicit = true\n"
        "explicit_package_bases = true\n"
        "namespace_packages = true\n"
        'mypy_path = "quality"\n'
        "show_error_codes = true\n",
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "start.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "__init__.py").write_text("", encoding="utf-8")
    e2e_file = tmp_path / "tests" / "routes" / "test_sample.py"
    e2e_file.parent.mkdir(parents=True)
    e2e_file.write_text(
        "def test_sample(untyped_fixture) -> None:\n    assert untyped_fixture\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_gate, "check_strict_tools", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_ruff_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_vulture_findings", lambda _py: [])
    monkeypatch.setattr(quality_gate, "collect_suppression_findings", list)

    assert quality_gate.main() == 1
    err = capsys.readouterr().err
    assert "QUALITY GATE FAILED" in err
    assert "[mypy] tests/routes/test_sample.py:1 [no-untyped-def]" in err

    e2e_file.write_text(
        "def test_sample(typed_fixture: int) -> None:\n    assert typed_fixture == 1\n",
        encoding="utf-8",
    )
    assert quality_gate.main() == 0
    assert "QUALITY GATE PASSED" in capsys.readouterr().out


def test_collect_vulture_does_not_duplicate_whitelist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`collect_vulture_findings` не дублирует whitelist и исключает тесты/conftest."""
    captured: list[list[str]] = []

    def fake_run_tool(args: list[str]) -> subprocess.CompletedProcess[str]:
        captured.append(args)
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout="", stderr=""
        )

    monkeypatch.setattr(quality_checks, "run_tool", fake_run_tool)

    assert quality_checks.collect_vulture_findings(sys.executable) == []
    assert len(captured) == 1
    assert captured[0][:3] == [sys.executable, "-m", "vulture"]
    targets = captured[0][3:]
    assert targets.count("quality/vulture_whitelist.py") == 1
    assert "start.py" in targets
    assert "deployment/scoped_env.py" in targets
    assert any(path.startswith("src/") for path in targets)
    assert any(path.startswith("quality/") for path in targets)
    assert all(
        "tests" not in Path(path).parts and Path(path).name != "conftest.py"
        for path in targets
    ), targets


def test_audit_prep_checks_requirements_test_and_allows_gunicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`audit_prep` допускает `gunicorn` и проверяет `requirements-test.txt`."""
    deployment = tmp_path / "deployment"
    deployment.mkdir(parents=True)
    (deployment / "requirements.txt").write_text("gunicorn==25.3.0\n", encoding="utf-8")
    (deployment / "requirements-test.txt").write_text(
        "pytest==9.2.0\nunused-test-pkg==1.0.0\n",
        encoding="utf-8",
    )
    (deployment / "requirements-dev.txt").write_text("ruff==0.15.9\n", encoding="utf-8")

    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(audit_prep, "_collect_imported_roots", lambda: set())

    findings = audit_prep._collect_unused_requirements()
    assert not any("gunicorn" in item for item in findings), findings
    assert findings == [
        "- `deployment/requirements-test.txt`: `unused-test-pkg` не найден в импортах"
    ]


@pytest.mark.parametrize(
    "form_name,snippet",
    [
        ("single_skip", "pytestmark = pytest.mark.skip\n"),
        (
            "single_skipif",
            'pytestmark = pytest.mark.skipif(True, reason="blocked")\n',
        ),
        ("single_xfail", 'pytestmark = pytest.mark.xfail(reason="broken")\n'),
        ("list_skip", "pytestmark = [pytest.mark.slow, pytest.mark.skip]\n"),
        (
            "list_skipif",
            'pytestmark = [pytest.mark.skipif(True, reason="blocked")]\n',
        ),
        (
            "multiline_list_xfail",
            "pytestmark = [\n"
            "    pytest.mark.slow,\n"
            '    pytest.mark.xfail(reason="broken"),\n'
            "]\n",
        ),
    ],
)
def test_guard_blocks_module_pytestmark_skips_in_all_test_dirs(
    tmp_path: Path,
    form_name: str,
    snippet: str,
) -> None:
    """Модульные skip/skipif/xfail блокируются в новом файле, индексе и белом списке."""
    _init_git_repo(tmp_path)
    test_dirs = ("tests/routes", "src/tests", "src/db/tests")
    existing_rels: list[str] = []
    for rel_dir in test_dirs:
        target_dir = tmp_path / "server" / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        existing_rel = f"{rel_dir}/test_existing_{form_name}.py"
        (tmp_path / "server" / existing_rel).write_text(
            "import pytest\ndef test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        existing_rels.append(existing_rel)
    subprocess.run(
        ["git", "add", *[f"server/{rel}" for rel in existing_rels]],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "add existing tests"], cwd=tmp_path, check=True
    )

    for rel_dir, existing_rel in zip(test_dirs, existing_rels, strict=True):
        existing_file = tmp_path / "server" / existing_rel

        # 1. Новый неотслеживаемый файл.
        untracked_rel = f"{rel_dir}/test_new_{form_name}.py"
        untracked_file = tmp_path / "server" / untracked_rel
        untracked_file.write_text(
            f"import pytest\n{snippet}def test_case() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        v_untracked = find_guard_violations(tmp_path, "server/", None)
        assert any(
            "skip/xfail" in v and untracked_rel in v for v in v_untracked
        ), v_untracked
        untracked_file.unlink()

        # 2. Новый файл в индексе (включая staged-only с откатом working tree).
        staged_rel = f"{rel_dir}/test_staged_{form_name}.py"
        staged_file = tmp_path / "server" / staged_rel
        staged_file.write_text(
            f"import pytest\n{snippet}def test_case() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", f"server/{staged_rel}"], cwd=tmp_path, check=True)
        staged_file.write_text(
            "def test_case() -> None:\n    assert True\n", encoding="utf-8"
        )
        v_staged = find_guard_violations(tmp_path, "server/", None)
        assert any("skip/xfail" in v and staged_rel in v for v in v_staged), v_staged
        subprocess.run(
            ["git", "rm", "-qf", f"server/{staged_rel}"], cwd=tmp_path, check=True
        )

        # 3. Добавление модульного маркера в существующий тест блокируется
        # в working tree и в staged-индексе.
        existing_file.write_text(
            f"import pytest\n{snippet}def test_ok() -> None:\n    assert True\n",
            encoding="utf-8",
        )
        v_allowed_wt = find_guard_violations(tmp_path, "server/", None)
        assert any(
            "skip/xfail" in v and existing_rel in v for v in v_allowed_wt
        ), v_allowed_wt

        subprocess.run(
            ["git", "add", f"server/{existing_rel}"], cwd=tmp_path, check=True
        )
        subprocess.run(
            ["git", "checkout", "--", f"server/{existing_rel}"],
            cwd=tmp_path,
            check=True,
        )
        v_allowed_staged = find_guard_violations(tmp_path, "server/", None)
        assert any(
            "skip/xfail" in v and existing_rel in v for v in v_allowed_staged
        ), v_allowed_staged
        subprocess.run(
            ["git", "reset", "-q", "HEAD", "--", f"server/{existing_rel}"],
            cwd=tmp_path,
            check=True,
        )


@pytest.mark.parametrize(
    "rel_dir",
    [
        "tests/spec/routes",
        "src/tests",
        "src/db/tests",
    ],
)
def test_guard_allows_regular_pytestmark_and_keeps_decorator_checks(
    tmp_path: Path,
    rel_dir: str,
) -> None:
    """Обычные маркеры и параметризация проходят, а декораторы/вызовы блокируются."""
    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    target_dir = tmp_path / "server" / rel_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    existing_rel = f"{rel_dir}/test_allowed_existing.py"
    existing_file = tmp_path / "server" / existing_rel
    existing_file.write_text(
        "import pytest\ndef test_ok() -> None:\n    assert True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", f"server/{existing_rel}"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add clean test"], cwd=tmp_path, check=True
    )
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0904-marks"], cwd=tmp_path, check=True
    )
    if is_protected_test_file(existing_rel):
        _commit_test_approval(
            tmp_path,
            "0904-marks",
            [existing_rel],
            reason="Проверка обычных маркеров pytest",
        )

    clean_body = (
        "import pytest\n"
        "pytestmark = [\n"
        "    pytest.mark.slow,\n"
        '    pytest.mark.usefixtures("db"),\n'
        "    pytest.mark.skipped,\n"
        "]\n"
        '@pytest.mark.parametrize("value", [1, 2])\n'
        "def test_ok(value: int) -> None:\n"
        "    assert value > 0\n"
    )

    # Новый неотслеживаемый файл, файл в индексе и правка разрешённого старого теста.
    new_file = tmp_path / "server" / f"{rel_dir}/test_clean_new.py"
    new_file.write_text(clean_body, encoding="utf-8")

    staged_rel = f"{rel_dir}/test_clean_staged.py"
    staged_file = tmp_path / "server" / staged_rel
    staged_file.write_text(clean_body, encoding="utf-8")
    subprocess.run(["git", "add", f"server/{staged_rel}"], cwd=tmp_path, check=True)

    existing_file.write_text(clean_body, encoding="utf-8")
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Старые отрицательные примеры (декораторы и прямые вызовы) всё так же блокируются.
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


def test_audit_prep_requirements_includes_nested_dedup_and_cycles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Включения `-r`/`--requirement` разрешаются от файла, без дублей и циклов."""
    deployment = tmp_path / "deployment"
    nested = deployment / "nested"
    nested.mkdir(parents=True)

    (deployment / "requirements.txt").write_text(
        "--extra-index-url https://example.com/simple\n"
        "-r nested/base.txt\n"
        "--requirement=nested/extra.txt\n"
        "gunicorn==27.0.1\n",
        encoding="utf-8",
    )
    (deployment / "requirements-dev.txt").write_text(
        "-r nested/base.txt\n-r requirements-test.txt\nruff==0.17.6\n",
        encoding="utf-8",
    )
    (deployment / "requirements-test.txt").write_text(
        "pytest==9.2.0\n",
        encoding="utf-8",
    )
    (nested / "base.txt").write_text(
        "-r ../requirements.txt\n-r leaf.txt\nunused-base-pkg==1.0.0\n",
        encoding="utf-8",
    )
    (nested / "leaf.txt").write_text(
        "-r base.txt\nunused-leaf-pkg==2.0.0\n",
        encoding="utf-8",
    )
    (nested / "extra.txt").write_text(
        "-r missing-file.txt\nunused-extra-pkg==3.0.0\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(audit_prep, "_collect_imported_roots", lambda: set())

    findings = audit_prep._collect_unused_requirements()
    assert findings == [
        "- `deployment/nested/base.txt`: `unused-base-pkg` не найден в импортах",
        "- `deployment/nested/extra.txt`: `unused-extra-pkg` не найден в импортах",
        "- `deployment/nested/leaf.txt`: `unused-leaf-pkg` не найден в импортах",
    ]


def test_audit_prep_requirements_base_file_covered_without_false_positives(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Все четыре файла `requirements*.txt` охвачены; директивы `-r` не дают шума."""
    deployment = tmp_path / "deployment"
    deployment.mkdir(parents=True)

    (deployment / "requirements-base.txt").write_text(
        "Flask==3.1.3\ngunicorn==27.0.1\nunused-in-base==0.1.0\n",
        encoding="utf-8",
    )
    (deployment / "requirements.txt").write_text(
        "-r requirements-base.txt\nmysqlclient==2.2.8\n",
        encoding="utf-8",
    )
    (deployment / "requirements-test.txt").write_text(
        "pytest==9.2.0\n",
        encoding="utf-8",
    )
    (deployment / "requirements-dev.txt").write_text(
        "mypy==2.4.1\n-r requirements-base.txt\n-r requirements-test.txt\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(audit_prep, "_collect_imported_roots", lambda: {"flask"})

    findings = audit_prep._collect_unused_requirements()
    assert findings == [
        "- `deployment/requirements-base.txt`: `unused-in-base` не найден в импортах"
    ]


def _init_import_linter_project(root: Path) -> None:
    """Создаёт минимальное дерево `src/` и копирует реальный `pyproject.toml`.

    Структура повторяет реальный пакет `server/src/` (включая namespace-пакеты
    `src`, `src.api`, `src.db` и легитимные исключения `src.api.shared` /
    `src.api.schemas.base`), чтобы проверять контракты `import-linter` без моков.
    """
    root.mkdir(parents=True, exist_ok=True)
    src_pyproject = quality_checks.SERVER_ROOT / "pyproject.toml"
    (root / "pyproject.toml").write_text(
        src_pyproject.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    files: dict[str, str] = {
        "src/config.py": "VALUE = 1\n",
        "src/request_status.py": "OK = 0\n",
        "src/log.py": "from . import config\n",
        "src/db/scheme/__init__.py": "from . import base, user\n",
        "src/db/scheme/base.py": "import sqlalchemy\nINT32_MAX = 2147483647\n",
        "src/db/scheme/user.py": "from . import base\n",
        "src/db/article.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/article_feed.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/auth.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/comment.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/health.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/init_db.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/rows.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/db/user.py": "import sqlalchemy\nfrom . import scheme\n",
        "src/backend.py": "from .db import article, user\n",
        "src/api/decorators.py": "from .. import config, request_status\n",
        "src/api/errors.py": "from .. import request_status\n",
        "src/api/registry.py": "from .. import request_status\n",
        "src/api/text_rules.py": "MAX_LEN = 64\n",
        "src/api/shared.py": (
            "import sqlalchemy\n"
            "from ..db import auth, rows\n"
            "from ..db.scheme.base import INT32_MAX\n"
        ),
        "src/api/openapi.py": "from ..db.scheme.base import INT32_MAX\n",
        "src/api/schemas/__init__.py": "from . import articles, base\n",
        "src/api/schemas/base.py": "from ...db import scheme\n",
        "src/api/schemas/articles.py": (
            "from ...db.scheme.base import INT32_MAX\nfrom . import base\n"
        ),
        "src/api/routes/__init__.py": "from . import articles\n",
        "src/api/routes/articles.py": (
            "from ... import backend\n"
            "from ...db import article\n"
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
    env = os.environ.copy()
    # Изолируем PYTHONPATH строго на временный проект, чтобы grimp не подхватил
    # рабочий server/src/ из внешнего окружения verify.sh.
    env["PYTHONPATH"] = str(project_root)
    return subprocess.run(
        [il_bin, "--no-cache"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_import_linter_blocks_routes_direct_scheme_and_sqlalchemy(
    tmp_path: Path,
) -> None:
    """Контракт разрешает shared/schemas.base и блокирует прямые импорты из routes."""
    clean_root = tmp_path / "clean"
    _init_import_linter_project(clean_root)
    clean_proc = _run_import_linter(clean_root)
    assert clean_proc.returncode == 0, clean_proc.stdout + clean_proc.stderr

    cases = (
        (
            "route_imports_scheme",
            "src/api/routes/articles.py",
            "from src.db import scheme\n",
        ),
        (
            "new_route_imports_scheme_base",
            "src/api/routes/communities.py",
            "from ...db.scheme.base import INT32_MAX\n",
        ),
        (
            "route_imports_sqlalchemy",
            "src/api/routes/articles.py",
            "import sqlalchemy\n",
        ),
        (
            "route_imports_sqlalchemy_orm",
            "src/api/routes/articles.py",
            "from sqlalchemy.orm import Session\n",
        ),
    )
    for case_name, target_rel, bad_import in cases:
        case_root = tmp_path / case_name
        _init_import_linter_project(case_root)
        target = case_root / target_rel
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(f"{existing}{bad_import}", encoding="utf-8")
        proc = _run_import_linter(case_root)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"{case_name}: ожидался отказ lint-imports"
        assert (
            "API routes do not directly import DB scheme or SQLAlchemy BROKEN"
            in combined
        ), (case_name, combined)


@pytest.mark.parametrize(
    "helper_module",
    ["decorators", "errors", "registry", "text_rules"],
)
def test_import_linter_blocks_api_core_helpers_scheme_and_sqlalchemy(
    tmp_path: Path,
    helper_module: str,
) -> None:
    """Вспомогательные модули src.api.* изолированы от src.db.scheme и sqlalchemy."""
    cases = (
        ("direct_scheme", "from src.db.scheme import base\n"),
        ("direct_sqlalchemy", "import sqlalchemy\n"),
        ("indirect_via_shared", "from . import shared\n"),
    )
    for case_name, bad_import in cases:
        case_root = tmp_path / f"{helper_module}_{case_name}"
        _init_import_linter_project(case_root)
        target = case_root / "src" / "api" / f"{helper_module}.py"
        target.write_text(
            f"{target.read_text(encoding='utf-8')}{bad_import}",
            encoding="utf-8",
        )
        proc = _run_import_linter(case_root)
        combined = proc.stdout + proc.stderr
        assert (
            proc.returncode != 0
        ), f"{helper_module}/{case_name}: ожидался отказ lint-imports"
        assert (
            "API core helpers stay isolated from DB scheme and SQLAlchemy BROKEN"
            in combined
        ), (helper_module, case_name, combined)


def test_import_linter_blocks_db_scheme_importing_new_db_modules(
    tmp_path: Path,
) -> None:
    """Контракт src.db.scheme ловит новые модули и подпакеты src.db.* без списка."""
    cases = (
        (
            "new_module_direct",
            {"src/db/community.py": "TABLE = 'communities'\n"},
            "from .. import community\n",
        ),
        (
            "new_subpackage_direct",
            {
                "src/db/drafts/__init__.py": "",
                "src/db/drafts/queries.py": "def get_draft() -> None:\n    pass\n",
            },
            "from src.db.drafts import queries\n",
        ),
        (
            "new_module_indirect",
            {
                "src/db/community.py": "TABLE = 'communities'\n",
                "src/helper.py": "from .db import community\n",
            },
            "from src import helper\n",
        ),
    )
    for case_name, extra_files, scheme_import in cases:
        case_root = tmp_path / case_name
        _init_import_linter_project(case_root)
        for rel_path, content in extra_files.items():
            file_path = case_root / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
        scheme_user = case_root / "src" / "db" / "scheme" / "user.py"
        scheme_user.write_text(
            f"{scheme_user.read_text(encoding='utf-8')}{scheme_import}",
            encoding="utf-8",
        )
        proc = _run_import_linter(case_root)
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"{case_name}: ожидался отказ lint-imports"
        assert (
            "DB scheme stays isolated from queries and upper layers BROKEN" in combined
        ), (case_name, combined)


def test_collect_vulture_detects_prod_orphan_called_only_from_tests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`vulture` не сканирует `*/tests/*` и `conftest.py` и ловит мёртвый код.

    Репозиторий намеренно размещён внутри родительского каталога `tests/`, чтобы
    проверить устойчивость фильтра к сегменту `tests` выше `SERVER_ROOT`.
    """
    real_pyproject = (quality_checks.SERVER_ROOT / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    repo_root = tmp_path / "tests" / "repo" / "server"
    (repo_root / "src" / "tests").mkdir(parents=True)
    (repo_root / "src" / "pkg" / "tests").mkdir(parents=True)
    (repo_root / "quality" / "tests").mkdir(parents=True)
    (repo_root / "pyproject.toml").write_text(real_pyproject, encoding="utf-8")
    (repo_root / "start.py").write_text(
        "from quality.helper import live_quality\n"
        "from src.mod import live_helper\n"
        "_ = (live_helper(), live_quality())\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "mod.py").write_text(
        "def live_helper() -> int:\n"
        "    return 1\n\n"
        "def orphan_from_unit_test() -> int:\n"
        "    return 2\n\n"
        "def orphan_from_nested_test() -> int:\n"
        "    return 3\n\n"
        "def orphan_from_conftest() -> int:\n"
        "    return 4\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "tests" / "test_mod.py").write_text(
        "from src.mod import orphan_from_unit_test\n"
        "def test_it() -> None:\n"
        "    assert orphan_from_unit_test() == 2\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "pkg" / "tests" / "test_pkg.py").write_text(
        "from src.mod import orphan_from_nested_test\n"
        "def test_nested() -> None:\n"
        "    assert orphan_from_nested_test() == 3\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "conftest.py").write_text(
        "from src.mod import orphan_from_conftest\n" "_ = orphan_from_conftest()\n",
        encoding="utf-8",
    )
    (repo_root / "quality" / "helper.py").write_text(
        "def live_quality() -> int:\n"
        "    return 5\n\n"
        "def orphan_from_quality_test() -> int:\n"
        "    return 6\n",
        encoding="utf-8",
    )
    (repo_root / "quality" / "tests" / "test_helper.py").write_text(
        "from quality.helper import orphan_from_quality_test\n"
        "def test_helper() -> None:\n"
        "    assert orphan_from_quality_test() == 6\n",
        encoding="utf-8",
    )
    (repo_root / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    findings = quality_checks.collect_vulture_findings(sys.executable)

    assert {(f.file, f.code) for f in findings} == {
        ("src/mod.py", "unused function 'orphan_from_unit_test' (60% confidence)"),
        ("src/mod.py", "unused function 'orphan_from_nested_test' (60% confidence)"),
        ("src/mod.py", "unused function 'orphan_from_conftest' (60% confidence)"),
        (
            "quality/helper.py",
            "unused function 'orphan_from_quality_test' (60% confidence)",
        ),
    }


def test_collect_vulture_ignores_field_validator_without_test_references(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`@field_validator` распознаётся конфигом `pyproject.toml` без тестовых ссылок."""
    real_pyproject = (quality_checks.SERVER_ROOT / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    repo_root = tmp_path / "server"
    (repo_root / "src").mkdir(parents=True)
    (repo_root / "quality").mkdir(parents=True)
    (repo_root / "pyproject.toml").write_text(real_pyproject, encoding="utf-8")
    (repo_root / "start.py").write_text(
        "from src.schema import SampleModel\n"
        'sample = SampleModel(title="ok")\n'
        "_ = sample.title\n",
        encoding="utf-8",
    )
    (repo_root / "src" / "schema.py").write_text(
        "from pydantic import BaseModel, field_validator\n\n"
        "class SampleModel(BaseModel):\n"
        "    title: str\n\n"
        '    @field_validator("title", mode="before")\n'
        "    @classmethod\n"
        "    def _check_title(cls, value: str) -> str:\n"
        "        _ = cls.model_fields\n"
        "        return value\n",
        encoding="utf-8",
    )
    (repo_root / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    assert quality_checks.collect_vulture_findings(sys.executable) == []


def test_collect_vulture_handles_empty_tree_without_crashing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Пустой корень без Python-файлов возвращает `[]`, не роняя `vulture`."""
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    assert quality_checks.collect_vulture_findings(sys.executable) == []


def test_guard_base_ref_blocks_staged_only_changes_with_clean_worktree(
    tmp_path: Path,
) -> None:
    """Режим `--base <ref>` ловит staged-only правки при чистом working tree."""
    _init_git_repo(tmp_path)
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "app.ts").write_text(
        "export const a = 1;\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "client/app.ts"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add client file"], cwd=tmp_path, check=True
    )

    # Позитивная граница: на чистом репозитории `--base HEAD` не даёт нарушений.
    assert find_guard_violations(tmp_path, "server/", "HEAD") == []

    srv = tmp_path / "server"
    # 1. Защищённый конфиг, подавления в src/, skip и правка старого теста,
    #    внутренний мок в новом тесте и правка вне server/ — все в индексе.
    (srv / "pyproject.toml").write_text(
        "[tool.ruff]\nline-length = 120\n", encoding="utf-8"
    )
    (srv / "src" / "app.py").write_text(
        "x = 1  # noqa: F401\ny: int = 'bad'  # type: ignore[assignment]\n",
        encoding="utf-8",
    )
    (srv / "tests" / "routes" / "test_demo.py").write_text(
        "import pytest\n"
        "@pytest.mark.skip\n"
        "def test_ok() -> None:\n"
        "    assert False\n",
        encoding="utf-8",
    )
    staged_mock = srv / "tests" / "routes" / "test_staged_mock.py"
    staged_mock.write_text(
        "from unittest.mock import patch\n"
        "def test_bad() -> None:\n"
        "    with patch('src.db.user.get_user'):\n"
        "        assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "client" / "app.ts").write_text(
        "export const a = 2;\n", encoding="utf-8"
    )

    subprocess.run(
        [
            "git",
            "add",
            "server/pyproject.toml",
            "server/src/app.py",
            "server/tests/routes/test_demo.py",
            "server/tests/routes/test_staged_mock.py",
            "client/app.ts",
        ],
        cwd=tmp_path,
        check=True,
    )
    # Откатываем working tree к HEAD для всех отслеживаемых файлов и заменяем новый
    # тест на чистый, чтобы нарушения оставались строго в git-индексе.
    subprocess.run(
        [
            "git",
            "restore",
            "--worktree",
            "--source=HEAD",
            "server/pyproject.toml",
            "server/src/app.py",
            "server/tests/routes/test_demo.py",
            "client/app.ts",
        ],
        cwd=tmp_path,
        check=True,
    )
    staged_mock.write_text(
        "def test_bad() -> None:\n    assert True\n", encoding="utf-8"
    )

    violations = find_guard_violations(tmp_path, "server/", "HEAD")
    assert any(
        "Затронут защищённый файл" in v and "pyproject.toml" in v for v in violations
    ), violations
    assert any("noqa" in v and "src/app.py" in v for v in violations), violations
    assert any("type-ignore" in v and "src/app.py" in v for v in violations), violations
    assert any(
        "skip/xfail" in v and "tests/routes/test_demo.py" in v for v in violations
    ), violations
    assert any(
        "изменена или удалена строка защищённого теста" in v
        and "tests/routes/test_demo.py" in v
        for v in violations
    ), violations
    assert any(
        "Запрещённый мок внутреннего модуля" in v
        and "tests/routes/test_staged_mock.py" in v
        for v in violations
    ), violations
    assert any("client/app.ts" in v for v in violations), violations

    # Даже если новый staged-тест полностью удалён из working tree, `:path` проверяется.
    staged_mock.unlink()
    violations_deleted_wt = find_guard_violations(tmp_path, "server/", "HEAD")
    assert any(
        "Запрещённый мок внутреннего модуля" in v
        and "tests/routes/test_staged_mock.py" in v
        for v in violations_deleted_wt
    ), violations_deleted_wt


def test_guard_blocks_non_ascii_untracked_and_staged_files(tmp_path: Path) -> None:
    """`run_git` с `-c core.quotepath=false` ловит нарушения в не-ASCII путях."""
    _init_git_repo(tmp_path)
    # Явно включаем core.quotepath=true в локальном репо, чтобы тест не зависел
    # от глобального ~/.gitconfig машины.
    subprocess.run(
        ["git", "config", "core.quotepath", "true"], cwd=tmp_path, check=True
    )

    srv = tmp_path / "server"
    # Чистый файл с кириллическим именем не вызывает ложных срабатываний.
    clean_file = srv / "tests" / "routes" / "test_чистый.py"
    clean_file.write_text("def test_ok() -> None:\n    assert True\n", encoding="utf-8")
    assert find_guard_violations(tmp_path, "server/", None) == []
    assert find_guard_violations(tmp_path, "server/", "HEAD") == []

    # 1. Untracked файл с не-ASCII именем и тремя нарушениями.
    bad_file = srv / "tests" / "routes" / "test_тест.py"
    bad_file.write_text(
        "import pytest\n"
        "from unittest.mock import patch\n"
        "@pytest.mark.skip\n"
        "def test_bad() -> None:\n"
        "    x = 1  # noqa: F401\n"
        "    with patch('src.db.user.get_user'):\n"
        "        assert x == 1\n",
        encoding="utf-8",
    )
    for base_ref in (None, "HEAD"):
        violations = find_guard_violations(tmp_path, "server/", base_ref)
        assert any(
            "skip/xfail" in v and "tests/routes/test_тест.py" in v for v in violations
        ), (base_ref, violations)
        assert any(
            "noqa" in v and "tests/routes/test_тест.py" in v for v in violations
        ), (base_ref, violations)
        assert any(
            "Запрещённый мок внутреннего модуля" in v
            and "tests/routes/test_тест.py" in v
            for v in violations
        ), (base_ref, violations)

    # 2. Staged-only нарушения в файле с не-ASCII именем (working tree очищен).
    subprocess.run(
        ["git", "add", "server/tests/routes/test_тест.py"],
        cwd=tmp_path,
        check=True,
    )
    bad_file.write_text("def test_bad() -> None:\n    assert True\n", encoding="utf-8")
    for base_ref in (None, "HEAD"):
        staged_violations = find_guard_violations(tmp_path, "server/", base_ref)
        assert any(
            "skip/xfail" in v and "tests/routes/test_тест.py" in v
            for v in staged_violations
        ), (base_ref, staged_violations)
        assert any(
            "noqa" in v and "tests/routes/test_тест.py" in v for v in staged_violations
        ), (base_ref, staged_violations)
        assert any(
            "Запрещённый мок внутреннего модуля" in v
            and "tests/routes/test_тест.py" in v
            for v in staged_violations
        ), (base_ref, staged_violations)

    # 3. Не-ASCII путь вне server/ тоже декодируется без восьмеричного экранирования.
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "тест.ts").write_text(
        "export const x = 1;\n", encoding="utf-8"
    )
    outside_violations = find_guard_violations(tmp_path, "server/", None)
    assert any("client/тест.ts" in v for v in outside_violations), outside_violations


def test_install_hooks_pre_commit_triggers_on_non_ascii_server_path(
    tmp_path: Path,
) -> None:
    """Pre-commit хук из `install-hooks.sh` запускает `verify.sh` на не-ASCII путях."""
    _init_git_repo(tmp_path)
    subprocess.run(
        ["git", "config", "core.quotepath", "true"], cwd=tmp_path, check=True
    )

    srv_quality = tmp_path / "server" / "quality"
    src_installer = quality_checks.SERVER_ROOT / "quality" / "install-hooks.sh"
    dst_installer = srv_quality / "install-hooks.sh"
    dst_installer.write_text(
        src_installer.read_text(encoding="utf-8"), encoding="utf-8"
    )
    dst_installer.chmod(0o755)

    marker = tmp_path / "verify_ran.txt"
    stub_verify = srv_quality / "verify.sh"
    stub_verify.write_text(
        f'#!/usr/bin/env bash\necho triggered > "{marker}"\n',
        encoding="utf-8",
    )
    stub_verify.chmod(0o755)

    install_proc = subprocess.run(
        ["bash", str(dst_installer)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert install_proc.returncode == 0, install_proc.stderr

    # Ставим в индекс только файл с кириллическим именем внутри server/.
    non_ascii_src = tmp_path / "server" / "src" / "модуль.py"
    non_ascii_src.write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "server/src/модуль.py"], cwd=tmp_path, check=True)

    hook_proc = subprocess.run(
        [str(tmp_path / ".git" / "hooks" / "pre-commit")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert hook_proc.returncode == 0, hook_proc.stderr
    assert marker.read_text(encoding="utf-8").strip() == "triggered"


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


def test_spec_guard_approve_canonical_manifest_and_validation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC-01: `approve` нормализует LF, исключает `tasks.md` и флаг `spec_required`."""
    change_dir = _create_demo_change(
        tmp_path, "0999-demo", spec_required=True, with_spec=True, with_design=True
    )
    # Записываем CRLF в spec.md, чтобы проверить нормализацию переводов строк.
    (change_dir / "spec.md").write_bytes(b"# Spec\r\n\r\n### REQ-SYS-999. Demo\r\n")

    rc = spec_guard.main(
        ["approve", "--change", "0999-demo", "--server-root", str(tmp_path / "server")]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "Закоммитьте server/changes/0999-demo/approved.sha256" in captured.out

    approved_file = change_dir / "approved.sha256"
    lines = approved_file.read_text(encoding="utf-8").splitlines()
    assert [line.split("  ", 1)[1] for line in lines] == [
        "proposal.md",
        "spec.md",
        "design.md",
    ]
    assert all("tasks.md" not in line for line in lines)

    # Перезапись spec.md тем же текстом с LF даёт идентичный дайджест.
    (change_dir / "spec.md").write_bytes(b"# Spec\n\n### REQ-SYS-999. Demo\n")
    assert spec_guard.verify_approved_dir(change_dir) == []

    # Отсутствие spec.md при spec_required: true блокируется.
    missing_spec_dir = _create_demo_change(
        tmp_path, "0998-no-spec", spec_required=True, with_spec=False
    )
    assert (
        spec_guard.main(
            [
                "approve",
                "--change",
                missing_spec_dir.name,
                "--server-root",
                str(tmp_path / "server"),
            ]
        )
        == 1
    )

    # При spec_required: false отсутствие spec.md допустимо.
    no_spec_needed = _create_demo_change(
        tmp_path, "0997-infra", spec_required=False, with_spec=False
    )
    assert (
        spec_guard.main(
            [
                "approve",
                "--change",
                no_spec_needed.name,
                "--server-root",
                str(tmp_path / "server"),
            ]
        )
        == 0
    )
    entries = spec_guard.parse_approved_manifest(
        (no_spec_needed / "approved.sha256").read_text(encoding="utf-8")
    )
    assert list(entries.keys()) == ["proposal.md"]

    # Пустое значение spec_required: в шапке отклоняется fail-closed.
    empty_flag_dir = tmp_path / "server" / "changes" / "0996-empty-flag"
    empty_flag_dir.mkdir(parents=True)
    (empty_flag_dir / "proposal.md").write_text(
        "---\nid: 0996\nspec_required:\n---\n# Empty\n", encoding="utf-8"
    )
    assert (
        spec_guard.main(
            [
                "approve",
                "--change",
                empty_flag_dir.name,
                "--server-root",
                str(tmp_path / "server"),
            ]
        )
        == 1
    )

    # Path traversal и отсутствие proposal.md отклоняются.
    assert (
        spec_guard.main(
            [
                "approve",
                "--change",
                "../escape",
                "--server-root",
                str(tmp_path / "server"),
            ]
        )
        == 1
    )
    (no_spec_needed / "proposal.md").unlink()
    assert (
        spec_guard.main(
            [
                "approve",
                "--change",
                no_spec_needed.name,
                "--server-root",
                str(tmp_path / "server"),
            ]
        )
        == 1
    )


def test_guard_approved_sha256_feature_branch_head_protection(
    tmp_path: Path,
) -> None:
    """AC-02: защита `approved.sha256` от `HEAD` на ветке фичи и негативные кейсы."""
    _init_git_repo(tmp_path)
    # Гарантируем ветку main и ответвляемся в change-0999-demo, где approved.sha256
    # отсутствует в merge-base main HEAD.
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0999-demo"], cwd=tmp_path, check=True
    )

    change_dir = _create_demo_change(
        tmp_path, "0999-demo", spec_required=True, with_spec=True, with_design=True
    )
    approved_path = spec_guard.generate_approved_sha256(change_dir)

    # 1. Незакоммиченный untracked approved.sha256 (?) → FAIL.
    untracked_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(?)" in v for v in untracked_violations
    ), untracked_violations

    # 2. Staged-only новый approved.sha256 (A) до коммита → FAIL.
    subprocess.run(["git", "add", "server/changes/0999-demo"], cwd=tmp_path, check=True)
    staged_new_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(A)" in v for v in staged_new_violations
    ), staged_new_violations

    # 3. После коммита пользователем на ветке фичи (при отсутствии в main) → PASS.
    subprocess.run(
        ["git", "commit", "-q", "-m", "approve spec"], cwd=tmp_path, check=True
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 4. Правка tasks.md и ROADMAP.md разрешена без переутверждения → PASS.
    (change_dir / "tasks.md").write_text("- [x] Step 1\n", encoding="utf-8")
    (tmp_path / "server" / "changes" / "ROADMAP.md").write_text(
        "# Roadmap\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 5. Правка 1 символа в spec.md → FAIL.
    orig_spec = (change_dir / "spec.md").read_text(encoding="utf-8")
    (change_dir / "spec.md").write_text(orig_spec + "!", encoding="utf-8")
    spec_edit_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "changes/0999-demo/spec.md" in v and "изменён после утверждения" in v
        for v in spec_edit_violations
    ), spec_edit_violations

    # 6. Staged-only правка spec.md (working tree откачен к HEAD) → FAIL.
    subprocess.run(
        ["git", "add", "server/changes/0999-demo/spec.md"], cwd=tmp_path, check=True
    )
    subprocess.run(
        [
            "git",
            "restore",
            "--worktree",
            "--source=HEAD",
            "server/changes/0999-demo/spec.md",
        ],
        cwd=tmp_path,
        check=True,
    )
    staged_spec_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "changes/0999-demo/spec.md" in v and "git-индексе" in v
        for v in staged_spec_violations
    ), staged_spec_violations
    assert not any(
        "изменён после утверждения" in v for v in staged_spec_violations
    ), staged_spec_violations
    subprocess.run(
        ["git", "reset", "-q", "HEAD", "--", "server/changes/0999-demo/spec.md"],
        cwd=tmp_path,
        check=True,
    )

    # 7. Перезапись approved.sha256 (working tree и staged-only) без allowlist → FAIL.
    orig_approved = approved_path.read_text(encoding="utf-8")
    approved_path.write_text(orig_approved + "# tampered\n", encoding="utf-8")
    tampered_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(M)" in v for v in tampered_violations
    ), tampered_violations
    assert any("Битый" in v for v in tampered_violations), tampered_violations

    subprocess.run(
        ["git", "add", "server/changes/0999-demo/approved.sha256"],
        cwd=tmp_path,
        check=True,
    )
    approved_path.write_text(orig_approved, encoding="utf-8")
    staged_approved_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(M)" in v for v in staged_approved_violations
    ), staged_approved_violations
    subprocess.run(
        [
            "git",
            "reset",
            "-q",
            "HEAD",
            "--",
            "server/changes/0999-demo/approved.sha256",
        ],
        cwd=tmp_path,
        check=True,
    )

    # 8. Одиночное удаление approved.sha256 (working tree и --cached) → FAIL.
    approved_path.unlink()
    single_rm_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(D)" in v for v in single_rm_violations
    ), single_rm_violations
    subprocess.run(
        ["git", "checkout", "--", "server/changes/0999-demo/approved.sha256"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "rm", "-q", "--cached", "server/changes/0999-demo/approved.sha256"],
        cwd=tmp_path,
        check=True,
    )
    cached_rm_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved.sha256" in v and "(D)" in v for v in cached_rm_violations
    ), cached_rm_violations
    subprocess.run(
        [
            "git",
            "reset",
            "-q",
            "HEAD",
            "--",
            "server/changes/0999-demo/approved.sha256",
        ],
        cwd=tmp_path,
        check=True,
    )

    # 9. Удаление перечисленного в approved.sha256 файла design.md → FAIL.
    (change_dir / "design.md").unlink()
    missing_listed_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "Отсутствует файл changes/0999-demo/design.md" in v
        for v in missing_listed_violations
    ), missing_listed_violations
    subprocess.run(
        ["git", "checkout", "--", "server/changes/0999-demo/design.md"],
        cwd=tmp_path,
        check=True,
    )

    # 10. ALLOW_PROTECTED_PATHS разрешает пересчёт approved.sha256, если хеши валидны,
    # но битая staged-версия approved.sha256 в индексе всё равно отклоняется.
    (change_dir / "design.md").write_text("# Design v2\n", encoding="utf-8")
    spec_guard.generate_approved_sha256(change_dir)
    assert (
        find_guard_violations(
            tmp_path,
            "server/",
            None,
            allowed_protected={"changes/0999-demo/approved.sha256"},
        )
        == []
    )
    valid_recomputed = approved_path.read_text(encoding="utf-8")
    approved_path.write_text("not-a-valid-hash  proposal.md\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "server/changes/0999-demo/approved.sha256"],
        cwd=tmp_path,
        check=True,
    )
    approved_path.write_text(valid_recomputed, encoding="utf-8")
    broken_staged_approved = find_guard_violations(
        tmp_path,
        "server/",
        None,
        allowed_protected={"changes/0999-demo/approved.sha256"},
    )
    assert any(
        "Битый staged-файл changes/0999-demo/approved.sha256" in v
        for v in broken_staged_approved
    ), broken_staged_approved
    subprocess.run(
        [
            "git",
            "reset",
            "-q",
            "HEAD",
            "--",
            "server/changes/0999-demo/approved.sha256",
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "checkout", "--", "server/changes/0999-demo"],
        cwd=tmp_path,
        check=True,
    )

    # 11. Полное удаление папки rm -rf (working tree) → PASS.
    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 12. Полное удаление папки git rm -rf (staged + working tree) → PASS.
    subprocess.run(
        ["git", "checkout", "--", "server/changes/0999-demo"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "rm", "-rq", "server/changes/0999-demo"],
        cwd=tmp_path,
        check=True,
    )
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_guard_approved_sha256_non_ascii_slug_and_partial_staged_rm(
    tmp_path: Path,
) -> None:
    """AC-02/AC-04: не-ASCII папка задачи и гибридное staged-удаление fail-closed."""
    _init_git_repo(tmp_path)
    subprocess.run(
        ["git", "config", "core.quotepath", "true"], cwd=tmp_path, check=True
    )

    change_dir = _create_demo_change(tmp_path, "0999-демо", spec_required=True)
    spec_guard.generate_approved_sha256(change_dir)
    subprocess.run(["git", "add", "server/changes/0999-демо"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "approve non-ascii spec"],
        cwd=tmp_path,
        check=True,
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Правка spec.md в не-ASCII папке блокируется.
    (change_dir / "spec.md").write_text("# Changed\n", encoding="utf-8")
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("changes/0999-демо/spec.md" in v for v in violations), violations
    subprocess.run(
        ["git", "checkout", "--", "server/changes/0999-демо/spec.md"],
        cwd=tmp_path,
        check=True,
    )

    # `git rm --cached -r` при оставшихся файлах на диске НЕ считается полным удалением.
    subprocess.run(
        ["git", "rm", "-rq", "--cached", "server/changes/0999-демо"],
        cwd=tmp_path,
        check=True,
    )
    partial_rm_violations = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "changes/0999-демо/approved.sha256" in v for v in partial_rm_violations
    ), partial_rm_violations

    # После удаления папки на диске полное удаление проходит.
    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []


def test_review_gate_diff_review_five_scenarios_and_staged_non_ascii(
    tmp_path: Path,
) -> None:
    """AC-03/AC-04: 5 сценариев diff_review + staged-only, non-ASCII и REJECT."""
    _init_git_repo(tmp_path)
    subprocess.run(
        ["git", "config", "core.quotepath", "true"], cwd=tmp_path, check=True
    )
    (tmp_path / "server" / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "server" / "src" / "новый.py").write_text("y = 1\n", encoding="utf-8")

    fp = spec_guard.compute_diff_fingerprint(tmp_path, "server/")

    def _make_payload(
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

    # (a) Валидный APPROVE с MINOR → PASS (rc=0).
    passed_a, errs_a = review_gate.evaluate_review_verdict(
        _make_payload(
            findings=[
                {
                    "severity": "MINOR",
                    "location": "src/app.py:1",
                    "summary": "minor note",
                }
            ]
        ),
        tmp_path,
        "server/",
    )
    assert passed_a and errs_a == []

    # (b) APPROVE с MAJOR или BLOCKER → FAIL.
    for sev in ("MAJOR", "BLOCKER"):
        passed_b, errs_b = review_gate.evaluate_review_verdict(
            _make_payload(
                findings=[
                    {
                        "severity": sev,
                        "location": "src/app.py:1",
                        "summary": "real bug",
                    }
                ]
            ),
            tmp_path,
            "server/",
        )
        assert not passed_b
        assert any(sev in err for err in errs_b), errs_b

    # (c) APPROVE с INSUFFICIENT_EVIDENCE или FAIL → FAIL.
    for status in ("INSUFFICIENT_EVIDENCE", "FAIL"):
        passed_c, errs_c = review_gate.evaluate_review_verdict(
            _make_payload(
                acceptance=[
                    {"id": "AC-01", "status": status, "evidence": "missing test"}
                ]
            ),
            tmp_path,
            "server/",
        )
        assert not passed_c
        assert any(status in err for err in errs_c), errs_c

    # (e) Битый JSON, пустой acceptance, отсутствующие поля, enum и дубли → FAIL.
    passed_e, errs_e = review_gate.evaluate_review_verdict(
        "{broken", tmp_path, "server/"
    )
    assert not passed_e
    assert any("Невалидный JSON" in err for err in errs_e), errs_e

    passed_empty_ac, errs_empty_ac = review_gate.evaluate_review_verdict(
        _make_payload(acceptance=[]), tmp_path, "server/"
    )
    assert not passed_empty_ac
    assert any("acceptance" in err for err in errs_empty_ac), errs_empty_ac

    base_dict: dict[str, object] = {
        "mode": "diff_review",
        "target_fingerprint": fp,
        "verdict": "APPROVE",
        "acceptance": [{"id": "AC-01", "status": "PASS", "evidence": "ok"}],
        "findings": [
            {"severity": "MINOR", "location": "src/app.py:1", "summary": "note"}
        ],
    }
    for missing_key in (
        "mode",
        "target_fingerprint",
        "verdict",
        "acceptance",
        "findings",
    ):
        broken_obj = {k: v for k, v in base_dict.items() if k != missing_key}
        ok_missing, errs_missing = review_gate.evaluate_review_verdict(
            json.dumps(broken_obj), tmp_path, "server/"
        )
        assert not ok_missing, missing_key
        assert any(missing_key in err for err in errs_missing), (
            missing_key,
            errs_missing,
        )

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
                    {"id": "AC-01", "status": "PASS", "evidence": "one"},
                    {"id": "AC-01", "status": "PASS", "evidence": "two"},
                ],
            }
        ),
        tmp_path,
        "server/",
    )
    assert not ok_dup and any("Дублирующийся" in err for err in errs_dup), errs_dup

    for bad_finding in (
        {"location": "a:1", "summary": "x"},
        {"severity": "CRITICAL", "location": "a:1", "summary": "x"},
        {"severity": "MINOR", "location": "", "summary": "x"},
        {"severity": "MINOR", "location": "a:1", "summary": ""},
    ):
        ok_find, errs_find = review_gate.evaluate_review_verdict(
            json.dumps({**base_dict, "findings": [bad_finding]}), tmp_path, "server/"
        )
        assert not ok_find and errs_find

    ok_bad_mode, errs_bad_mode = review_gate.evaluate_review_verdict(
        json.dumps({**base_dict, "mode": "unknown_review"}), tmp_path, "server/"
    )
    assert not ok_bad_mode and any("mode" in err for err in errs_bad_mode)

    ok_bad_verdict, errs_bad_verdict = review_gate.evaluate_review_verdict(
        json.dumps({**base_dict, "verdict": "MAYBE"}), tmp_path, "server/"
    )
    assert not ok_bad_verdict and any("verdict" in err for err in errs_bad_verdict)

    # Валидный REJECT также не проходит fail-closed гейт.
    passed_rej, errs_rej = review_gate.evaluate_review_verdict(
        _make_payload(
            verdict="REJECT",
            findings=[
                {"severity": "MAJOR", "location": "src/app.py:1", "summary": "bug"}
            ],
        ),
        tmp_path,
        "server/",
    )
    assert not passed_rej
    assert any("REJECT" in err for err in errs_rej), errs_rej

    # (d) Старый target_fingerprint после правки не-ASCII untracked файла → FAIL.
    (tmp_path / "server" / "src" / "новый.py").write_text("y = 2\n", encoding="utf-8")
    passed_d1, errs_d1 = review_gate.evaluate_review_verdict(
        _make_payload(), tmp_path, "server/"
    )
    assert not passed_d1
    assert any("target_fingerprint" in err for err in errs_d1), errs_d1

    # Staged-only правка (с откатом working tree) тоже меняет diff fingerprint → FAIL.
    fp_before_staged = spec_guard.compute_diff_fingerprint(tmp_path, "server/")
    (tmp_path / "server" / "src" / "app.py").write_text("x = 99\n", encoding="utf-8")
    subprocess.run(["git", "add", "server/src/app.py"], cwd=tmp_path, check=True)
    (tmp_path / "server" / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    passed_d2, errs_d2 = review_gate.evaluate_review_verdict(
        _make_payload(target_fp=fp_before_staged), tmp_path, "server/"
    )
    assert not passed_d2
    assert any("target_fingerprint" in err for err in errs_d2), errs_d2


def test_review_gate_spec_review_and_cli_exit_codes(tmp_path: Path) -> None:
    """AC-03: `spec_review`, независимость от `tasks.md` и CLI-коды выхода."""
    _init_git_repo(tmp_path)
    for script_name in (
        "guard_git.py",
        "spec_guard.py",
        "review_gate.py",
    ):
        src_file = quality_checks.SERVER_ROOT / "quality" / script_name
        dst = tmp_path / "server" / "quality" / script_name
        dst.write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")

    change_dir = _create_demo_change(tmp_path, "0999-demo", spec_required=True)
    spec_fp = spec_guard.compute_spec_fingerprint(change_dir)

    verdict_file = tmp_path / "verdict.json"
    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": spec_fp,
                "verdict": "APPROVE",
                "acceptance": [
                    {"id": "REQ-SYS-999", "status": "PASS", "evidence": "spec.md"}
                ],
                "findings": [
                    {
                        "severity": "MINOR",
                        "location": "spec.md:1",
                        "summary": "minor clarity",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    gate_script = tmp_path / "server" / "quality" / "review_gate.py"
    env = dict(os.environ, PYTHONPATH=str(tmp_path / "server" / "quality"))

    # Правка tasks.md не ломает spec_review fingerprint → rc=0.
    (change_dir / "tasks.md").write_text("- [x] Step 1\n", encoding="utf-8")
    ok_proc = subprocess.run(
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
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr

    # Правка 1 символа в spec.md инвалидирует fingerprint → rc!=0.
    (change_dir / "spec.md").write_text(
        "# Spec\n\n### REQ-SYS-999. Demo!\n", encoding="utf-8"
    )
    stale_proc = subprocess.run(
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
        capture_output=True,
        text=True,
        check=False,
    )
    assert stale_proc.returncode == 1
    assert "target_fingerprint" in stale_proc.stderr

    # Без --change (и без поля change в JSON) spec_review падает fail-closed.
    no_change_proc = subprocess.run(
        [sys.executable, str(gate_script), "--file", str(verdict_file)],
        cwd=tmp_path / "server",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_change_proc.returncode == 1
    assert "--change" in no_change_proc.stderr

    # Даже с --allow-empty-acceptance задача с AC-01 не допускает пустой acceptance.
    fresh_fp = spec_guard.compute_spec_fingerprint(change_dir)
    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": fresh_fp,
                "verdict": "APPROVE",
                "acceptance": [],
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    empty_ac_proc = subprocess.run(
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
        capture_output=True,
        text=True,
        check=False,
    )
    assert empty_ac_proc.returncode == 1
    assert "acceptance" in empty_ac_proc.stderr


def test_makefile_approve_spec_and_check_review_targets(tmp_path: Path) -> None:
    """AC-01/AC-03: реальные цели `make approve-spec` и `make check-review`."""
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    for rel in (
        "Makefile",
        "quality/guard_git.py",
        "quality/spec_guard.py",
        "quality/review_gate.py",
    ):
        src_file = quality_checks.SERVER_ROOT / rel
        dst = srv / rel
        dst.write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")

    change_dir = _create_demo_change(tmp_path, "0999-demo", spec_required=True)

    # Без CHANGE / FILE цели завершаются с ошибкой.
    no_change = subprocess.run(
        ["make", "approve-spec"],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_change.returncode != 0
    assert "CHANGE=" in no_change.stderr

    no_file = subprocess.run(
        ["make", "check-review"],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_file.returncode != 0
    assert "FILE=" in no_file.stderr

    # `make approve-spec CHANGE=0999-demo` создаёт approved.sha256 и даёт подсказку.
    approved = subprocess.run(
        ["make", "approve-spec", "CHANGE=0999-demo"],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert approved.returncode == 0, approved.stderr
    assert "Закоммитьте" in approved.stdout
    assert (change_dir / "approved.sha256").is_file()

    # `make check-review FILE=... CHANGE=0999-demo` проверяет spec_review.
    verdict_file = tmp_path / "verdict.json"
    verdict_file.write_text(
        json.dumps(
            {
                "mode": "spec_review",
                "target_fingerprint": spec_guard.compute_spec_fingerprint(change_dir),
                "verdict": "APPROVE",
                "acceptance": [
                    {"id": "AC-01", "status": "PASS", "evidence": "verified"}
                ],
                "findings": [],
            }
        ),
        encoding="utf-8",
    )
    checked = subprocess.run(
        [
            "make",
            "check-review",
            f"FILE={verdict_file}",
            "CHANGE=0999-demo",
        ],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stderr


def test_guard_five_categories_and_move_bypass_blocked(tmp_path: Path) -> None:
    """AC-02: группы 1–4 защищены от правок/удалений/переносов, группа 5 свободна,
    а skip/моки/подавления блокируются во всех 5 группах.
    """
    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    srv = tmp_path / "server"

    category_files = {
        "spec": "tests/spec/routes/test_a.py",
        "security": "tests/security/e2e/test_b.py",
        "infra": "tests/infra/perf/test_c.py",
        "quality": "tests/quality/test_d.py",
        "quality_dir": "quality/tests/test_e.py",
        "internal": "src/db/tests/test_internal.py",
    }
    for rel in category_files.values():
        p = srv / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("def test_one() -> None:\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add 5 categories"], cwd=tmp_path, check=True
    )
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0910-cats"], cwd=tmp_path, check=True
    )

    assert classify_test_category("tests/spec/routes/test_a.py") == "spec"
    assert classify_test_category("tests/security/e2e/test_b.py") == "security"
    assert classify_test_category("tests/infra/perf/test_c.py") == "infra"
    assert classify_test_category("tests/quality/test_d.py") == "quality"
    assert classify_test_category("quality/tests/test_e.py") == "quality"
    assert classify_test_category("src/db/tests/test_internal.py") == "internal"
    assert not is_protected_file("quality/tests/test_e.py")
    assert is_protected_file("quality/guard.py")
    assert is_protected_file("tests/helpers.py")
    assert is_protected_file("src/tests/db_guard.py")

    # 1. Группа 5 (internal): правка и удаление разрешены без approved_tests.json.
    internal_p = srv / category_files["internal"]
    internal_p.write_text(
        "def test_one() -> None:\n    assert 2 == 2\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []
    internal_p.unlink()
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Но skip, внутренний мок и директивы подавления в группе 5 по-прежнему блокируются.
    internal_p.write_text(
        "import pytest\nfrom unittest.mock import patch\n"
        "@pytest.mark.skip\ndef test_bad() -> None:  # noqa: F401\n"
        "    with patch('src.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    v_int = find_guard_violations(tmp_path, "server/", None)
    assert any("skip/xfail" in v for v in v_int), v_int
    assert any("src.db.user.get_user" in v for v in v_int), v_int
    assert any("noqa" in v for v in v_int), v_int
    subprocess.run(
        ["git", "checkout", "--", f"server/{category_files['internal']}"],
        cwd=tmp_path,
        check=True,
    )

    # 2. Дописывание нового теста (+-строки) в защищённые группы 1–4 разрешено.
    for key in ("spec", "security", "infra", "quality", "quality_dir"):
        p = srv / category_files[key]
        p.write_text(
            p.read_text(encoding="utf-8") + "\ndef test_two() -> None:\n    assert 1\n",
            encoding="utf-8",
        )
    assert find_guard_violations(tmp_path, "server/", None) == []
    subprocess.run(["git", "checkout", "--", "server/"], cwd=tmp_path, check=True)

    # 3. Правка существующей строки в каждой защищённой группе 1–4 блокируется.
    for key, expected_tag in (
        ("spec", "[spec]"),
        ("security", "[security]"),
        ("infra", "[infra]"),
        ("quality", "[quality]"),
        ("quality_dir", "[quality]"),
    ):
        p = srv / category_files[key]
        p.write_text("def test_one() -> None:\n    assert False\n", encoding="utf-8")
        v = find_guard_violations(tmp_path, "server/", None)
        assert any(
            expected_tag in item and category_files[key] in item for item in v
        ), (
            key,
            v,
        )
        subprocess.run(
            ["git", "checkout", "--", f"server/{category_files[key]}"],
            cwd=tmp_path,
            check=True,
        )

    # 4. В quality/tests/ skip и внутренний мок тоже блокируются, а строковая фикстура
    # и monkeypatch на модули quality/* (SERVER_ROOT на tmp_path) — разрешены.
    q_bypass = srv / "quality" / "tests" / "test_bypass.py"
    q_bypass.write_text(
        "import pytest\nfrom unittest.mock import patch\n"
        "@pytest.mark.skip\ndef test_skip() -> None:\n"
        "    with patch('src.db.user.get_user'):\n        assert True\n",
        encoding="utf-8",
    )
    v_q_bypass = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "skip/xfail" in item and "quality/tests/test_bypass.py" in item
        for item in v_q_bypass
    ), v_q_bypass
    assert any(
        "src.db.user.get_user" in item and "quality/tests/test_bypass.py" in item
        for item in v_q_bypass
    ), v_q_bypass

    q_bypass.write_text(
        "import quality_checks\n"
        "def test_legit(monkeypatch, tmp_path) -> None:\n"
        '    fixture = "@pytest.mark.skip\\n"\n'
        '    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)\n'
        "    assert fixture\n",
        encoding="utf-8",
    )
    assert find_guard_violations(tmp_path, "server/", None) == []
    q_bypass.unlink()

    # 5. Попытка обхода переносом из защищённой группы 1 в группу 5 блокируется.
    subprocess.run(
        [
            "git",
            "mv",
            "server/tests/spec/routes/test_a.py",
            "server/src/db/tests/test_a.py",
        ],
        cwd=tmp_path,
        check=True,
    )
    v_move = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "[spec]" in item and "tests/spec/routes/test_a.py" in item for item in v_move
    ), v_move


def test_guard_approved_tests_human_gate_and_head_protection(tmp_path: Path) -> None:
    """AC-03: approved_tests.json защищён относительно HEAD, fail-closed на пустой
    причине/неверном base_sha256, разрешает только указанный файл и переживает
    полное удаление папки changes/<slug>/ при закрытии задачи.
    """
    _init_git_repo(tmp_path)
    subprocess.run(["git", "branch", "-M", "main"], cwd=tmp_path, check=True)
    srv = tmp_path / "server"
    spec_a = srv / "tests" / "spec" / "routes" / "test_a.py"
    spec_b = srv / "tests" / "spec" / "routes" / "test_b.py"
    spec_a.parent.mkdir(parents=True, exist_ok=True)
    spec_a.write_text("def test_a() -> None:\n    assert 1 == 1\n", encoding="utf-8")
    spec_b.write_text("def test_b() -> None:\n    assert 2 == 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add spec tests"], cwd=tmp_path, check=True
    )
    subprocess.run(
        ["git", "checkout", "-q", "-b", "change-0911-gate"], cwd=tmp_path, check=True
    )
    change_dir = _create_demo_change(tmp_path, "0911-gate", spec_required=False)
    subprocess.run(["git", "add", "server/changes/0911-gate"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add proposal"], cwd=tmp_path, check=True
    )

    # 1. Пустая причина и незащищённый путь отклоняются fail-closed.
    with pytest.raises(ValueError, match="Причина"):
        test_approval.approve_test_changes(
            tmp_path, "server/", "0911-gate", ["tests/spec/routes/test_a.py"], "   "
        )
    with pytest.raises(ValueError, match="не относится к защищённым"):
        test_approval.approve_test_changes(
            tmp_path, "server/", "0911-gate", ["src/db/tests/test_x.py"], "Причина"
        )

    # 2. Незакоммиченный approved_tests.json (untracked/staged) блокируется без прав.
    manifest = test_approval.approve_test_changes(
        tmp_path,
        "server/",
        "0911-gate",
        ["tests/spec/routes/test_a.py"],
        "ADR 0035: изменилось правило ответа",
    )
    spec_a.write_text("def test_a() -> None:\n    assert 10 == 10\n", encoding="utf-8")
    v_untracked = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_tests.json" in v for v in v_untracked), v_untracked
    assert any("tests/spec/routes/test_a.py" in v for v in v_untracked), v_untracked

    subprocess.run(["git", "add", str(manifest)], cwd=tmp_path, check=True)
    v_staged = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_tests.json" in v for v in v_staged), v_staged

    # 3. После коммита правка test_a.py проходит, а test_b.py — блокируется.
    subprocess.run(
        ["git", "commit", "-q", "-m", "approve test_a"], cwd=tmp_path, check=True
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    spec_b.write_text("def test_b() -> None:\n    assert 20 == 20\n", encoding="utf-8")
    v_other = find_guard_violations(tmp_path, "server/", None)
    assert any("tests/spec/routes/test_b.py" in v for v in v_other), v_other
    subprocess.run(
        ["git", "checkout", "--", "server/tests/spec/routes/test_b.py"],
        cwd=tmp_path,
        check=True,
    )

    # 4. Незакоммиченная модификация M (в working tree и staged) блокируется.
    orig_manifest = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        orig_manifest.replace("изменилось правило ответа", "подменено агентом"),
        encoding="utf-8",
    )
    v_mod_wt = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_tests.json" in v and "(M)" in v for v in v_mod_wt), v_mod_wt
    subprocess.run(["git", "add", str(manifest)], cwd=tmp_path, check=True)
    v_mod_staged = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "approved_tests.json" in v and "(M)" in v for v in v_mod_staged
    ), v_mod_staged
    subprocess.run(
        ["git", "reset", "-q", "HEAD", "--", str(manifest)], cwd=tmp_path, check=True
    )
    subprocess.run(["git", "checkout", "--", str(manifest)], cwd=tmp_path, check=True)

    # 5. Частичное удаление одного approved_tests.json блокируется.
    manifest.unlink()
    v_partial = find_guard_violations(tmp_path, "server/", None)
    assert any("approved_tests.json" in v for v in v_partial), v_partial
    subprocess.run(["git", "checkout", "--", str(manifest)], cwd=tmp_path, check=True)

    # 5. Полное удаление папки changes/0911-gate/ при закрытии задачи проходит!
    shutil.rmtree(change_dir)
    assert find_guard_violations(tmp_path, "server/", None) == []

    # 6. Несовпадающий base_sha256 в закоммиченном manifest отклоняется fail-closed.
    subprocess.run(["git", "checkout", "--", str(change_dir)], cwd=tmp_path, check=True)
    bad_payload = {
        "entries": [
            {
                "path": "tests/spec/routes/test_a.py",
                "base_sha256": "0" * 64,
                "reason": "Устаревший хеш",
            }
        ]
    }
    manifest.write_text(json.dumps(bad_payload), encoding="utf-8")
    subprocess.run(["git", "add", str(manifest)], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "bad sha"], cwd=tmp_path, check=True)
    v_bad_sha = find_guard_violations(tmp_path, "server/", None)
    assert any("base_sha256" in v for v in v_bad_sha), v_bad_sha
    assert any("tests/spec/routes/test_a.py" in v for v in v_bad_sha), v_bad_sha


def test_makefile_approve_test_change_target(tmp_path: Path) -> None:
    """AC-03/AC-04: `make approve-test-change` проверяет аргументы и пишет JSON."""
    _init_git_repo(tmp_path)
    srv = tmp_path / "server"
    for rel in (
        "Makefile",
        "quality/guard_git.py",
        "quality/spec_guard.py",
        "quality/test_approval.py",
    ):
        src_file = quality_checks.SERVER_ROOT / rel
        dst = srv / rel
        dst.write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")

    change_dir = _create_demo_change(tmp_path, "0912-demo", spec_required=False)

    missing_reason = subprocess.run(
        [
            "make",
            "approve-test-change",
            "CHANGE=0912-demo",
            "FILE=tests/routes/test_demo.py",
        ],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_reason.returncode != 0
    assert "REASON=" in missing_reason.stderr

    ok = subprocess.run(
        [
            "make",
            "approve-test-change",
            "CHANGE=0912-demo",
            "FILE=tests/routes/test_demo.py",
            "REASON=Изменение контракта API",
        ],
        cwd=srv,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    manifest_file = change_dir / "approved_tests.json"
    assert manifest_file.is_file()
    parsed = test_approval.parse_approved_tests_manifest(
        manifest_file.read_text(encoding="utf-8")
    )
    assert "tests/routes/test_demo.py" in parsed
    assert parsed["tests/routes/test_demo.py"][1] == "Изменение контракта API"
