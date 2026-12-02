"""
Unit-тесты для скриптов Quality Gate (guard, quality_checks, cycle_check, quality_gate).
Проверяют как позитивные сценарии, так и негативные/граничные случаи без моков.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import audit_prep
import cycle_check
import pytest
import quality_checks
from quality_checks import (
    SUPPRESSION_PATTERNS,
    Finding,
    collect_file_size_findings,
    collect_suppression_findings,
)
import quality_gate
from quality_gate import compare_counts, compare_file_sizes

from guard import find_guard_violations, is_existing_test_file, is_protected_file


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
    assert any("изменена или удалена строка старого теста" in v for v in violations)

    # Проверяем удаление/переименование теста и работу при --base HEAD.
    demo.unlink()
    violations_base = find_guard_violations(tmp_path, "server/", "HEAD")
    assert any("Удалён или переименован" in v for v in violations_base)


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


def test_file_size_and_cycle_detection_under_tests_parent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверка циклов и лимитов работает, даже если путь содержит папку `tests`."""
    repo_root = tmp_path / "tests" / "repo" / "server"
    src_pkg = repo_root / "src" / "pkg"
    src_pkg.mkdir(parents=True)
    (repo_root / "start.py").write_text("x = 1\n", encoding="utf-8")
    (repo_root / "src" / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "a.py").write_text("from . import b\n", encoding="utf-8")
    (src_pkg / "b.py").write_text("from src.pkg import a\n", encoding="utf-8")
    (src_pkg / "big.py").write_text("x = 1\n" * 405, encoding="utf-8")

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", repo_root)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", repo_root)

    cycles = cycle_check.find_import_cycles()
    assert len(cycles) >= 1
    assert any("src.pkg.a" in c and "src.pkg.b" in c for c in cycles)

    oversized = collect_file_size_findings()
    assert oversized == {"src/pkg/big.py": 405}


def test_compare_counts_and_file_sizes_negative_cases() -> None:
    """Проверяет блокировку новых нарушений, роста baseline и файлов > 400 строк."""
    errs_new, _ = compare_counts(
        "ruff", [Finding("src/a.py", "F401", "src/a.py:1 [F401] unused")], {}
    )
    assert len(errs_new) == 1

    errs_growth, _ = compare_counts(
        "mypy",
        [Finding("src/a.py", "type-arg", "1"), Finding("src/a.py", "type-arg", "2")],
        {"src/a.py": {"type-arg": 1}},
    )
    assert len(errs_growth) == 2

    errs_quality, _ = compare_counts(
        "ruff",
        [Finding("quality/x.py", "E501", "long")],
        {"quality/x.py": {"E501": 10}},
    )
    assert len(errs_quality) == 1

    errs_size, imps_size = compare_file_sizes(
        {"src/db/user.py": 1057, "src/new.py": 401},
        {"src/db/user.py": 1056, "src/backend.py": 599},
    )
    assert len(errs_size) == 2
    assert any("<= 400" in imp for imp in imps_size)


def test_quality_gate_cli_fails_gracefully_on_missing_and_corrupted_baseline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """При отсутствии или порче baseline CLI завершается с кодом 1 и точным stderr."""
    monkeypatch.setattr(sys, "argv", ["quality_gate.py"])
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(quality_gate, "BASELINE_PATH", missing)
    assert quality_gate.main() == 1
    assert "не найден baseline-файл" in capsys.readouterr().err

    corrupted = tmp_path / "corrupted.json"
    corrupted.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(quality_gate, "BASELINE_PATH", corrupted)
    assert quality_gate.main() == 1
    assert "повреждён baseline" in capsys.readouterr().err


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


def test_guard_directory_boundaries_and_reject_log_append_only(
    tmp_path: Path,
) -> None:
    """Разрешены server/, decisions/, issues/; client/ и правка REJECT_LOG запрещены."""
    _init_git_repo(tmp_path)
    (tmp_path / "decisions").mkdir()
    (tmp_path / "decisions" / "0001.md").write_text("# ADR\n", encoding="utf-8")
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "0002.md").write_text("# Root issue\n", encoding="utf-8")
    (tmp_path / "server" / "issues").mkdir()
    (tmp_path / "server" / "issues" / "0001.md").write_text(
        "# Server issue\n", encoding="utf-8"
    )
    (tmp_path / "client").mkdir()
    (tmp_path / "client" / "app.ts").write_text("const x = 1;\n", encoding="utf-8")
    reject_log = tmp_path / "server" / "REJECT_LOG.md"
    # Намеренно без финального перевода строки, чтобы проверить append с \n.
    reject_log.write_text("| 2026-11-30 | t | err | desc | open |", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add dirs"], cwd=tmp_path, check=True)

    # Дописывание в REJECT_LOG.md и правка в decisions/ и issues/ разрешены.
    reject_log.write_text(
        "| 2026-11-30 | t | err | desc | open |\n"
        "| 2026-11-30 | t2 | err2 | desc2 | open |\n",
        encoding="utf-8",
    )
    (tmp_path / "decisions" / "0001.md").write_text("# ADR updated\n", encoding="utf-8")
    (tmp_path / "issues" / "0002.md").write_text(
        "# Root issue\n## Итог\n", encoding="utf-8"
    )
    (tmp_path / "server" / "issues" / "0001.md").write_text(
        "# Server issue\n## Итог\n", encoding="utf-8"
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Правка в client/ и удаление строки из REJECT_LOG.md блокируются.
    (tmp_path / "client" / "app.ts").write_text("const x = 2;\n", encoding="utf-8")
    reject_log.write_text("", encoding="utf-8")
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("client/app.ts" in v for v in violations)
    assert any("REJECT_LOG.md" in v for v in violations)


def test_collect_missing_route_tests_detects_gap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет выявление api_<method>_<type> без парного test_<method>_<type>."""
    routes_dir = tmp_path / "src" / "api" / "routes"
    e2e_dir = tmp_path / "tests" / "routes"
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
        "нет test_demo_post в tests/routes/test_demo.py"
    ]


def test_guard_blocks_mock_bypass_variants_and_staged_reject_log(
    tmp_path: Path,
) -> None:
    """Ловит patch.object/kwarg/алиас/a.b.c и staged-only правку REJECT_LOG.md."""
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

    reject_log = tmp_path / "server" / "REJECT_LOG.md"
    reject_log.write_text("| 2026-11-30 | t | err | desc | open |\n", encoding="utf-8")
    subprocess.run(["git", "add", "server/REJECT_LOG.md"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add log"], cwd=tmp_path, check=True)

    # Staged-only удаление строки с откатом рабочей копии.
    reject_log.write_text("", encoding="utf-8")
    subprocess.run(["git", "add", "server/REJECT_LOG.md"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "checkout", "--", "server/REJECT_LOG.md"], cwd=tmp_path, check=True
    )

    violations = find_guard_violations(tmp_path, "server/", None)
    mock_hits = [v for v in violations if "test_bypass_variants.py" in v]
    assert len(mock_hits) == 3
    assert any("REJECT_LOG.md" in v and "staged" in v for v in violations)


def test_audit_prep_snapshot_and_ruff_error_handling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет генерацию audit_snapshot (в т.ч. ESCALATE >= 2) и сбой ruff."""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "REJECT_LOG.md").write_text(
        "| Дата | Ветка/Задача | Класс ошибки | Суть | Статус |\n"
        "|---|---|---|---|---|\n"
        "| 2026-11-30 | t1 | dup-err | d1 | open |\n"
        "| 2026-11-30 | t2 | dup-err | d2 | open |\n"
        "| 2026-11-30 | t3 | closed-err | d3 | escalated -> ruff |\n"
        "| 2026-11-30 | t4 | closed-err | d4 | escalated -> ruff |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)

    snap = audit_prep.build_audit_snapshot(sys.executable)
    assert "`dup-err`: всего=2, open=2 **[ESCALATE >= 2]**" in snap
    assert "`closed-err`: всего=2, open=0\n" in snap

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


def test_audit_prep_duplicates_without_docstring_and_backticks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Поиск дублей игнорирует разные докстринги, а REJECT_LOG чистит бэктики."""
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
    (tmp_path / "REJECT_LOG.md").write_text(
        "| Дата | Ветка/Задача | Класс ошибки | Суть | Статус |\n"
        "|---|---|---|---|---|\n"
        "| 2026-11-30 | t1 | `dup-err` | d1 | open |\n"
        "| 2026-11-30 | t2 | dup-err | d2 | open |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)

    snap = audit_prep.build_audit_snapshot(sys.executable)
    assert "Дубль AST" in snap and "fn_a" in snap and "fn_b" in snap
    assert "`dup-err`: всего=2, open=2 **[ESCALATE >= 2]**" in snap
    assert "``dup-err``" not in snap
    assert "`unused_fake_pkg` не найден в импортах" in snap
    assert "`0001-demo.md` | Demo | accepted" in snap


def _copy_guard_scripts(tmp_path: Path) -> Path:
    """Копирует актуальные скрипты guard во временный репозиторий и коммитит их."""
    for script_name in (
        "guard.py",
        "guard_checks.py",
        "guard_git.py",
        "quality_checks.py",
    ):
        src_file = Path(quality_checks.SERVER_ROOT / "quality" / script_name)
        dst = tmp_path / "server" / "quality" / script_name
        dst.write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["git", "add", "server/quality"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add guard scripts"], cwd=tmp_path, check=True
    )
    return tmp_path / "server" / "quality" / "guard.py"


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
    """ALLOW_TEST_CHANGES_PATHS разрешает правку теста, но блокирует skip и конфиги."""
    _init_git_repo(tmp_path)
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
    env = dict(clean_env, ALLOW_TEST_CHANGES_PATHS="server/tests/routes/test_demo.py")

    demo_test = tmp_path / "server" / "tests" / "routes" / "test_demo.py"
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8"
    )
    ok_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert ok_proc.returncode == 0

    # Добавление skip в том же разрешённом тесте всё равно блокируется.
    demo_test.write_text(
        "import pytest\n@pytest.mark.skip\ndef test_ok() -> None:\n    assert 1 == 1\n",
        encoding="utf-8",
    )
    skip_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert skip_proc.returncode == 1
    assert "skip/xfail" in skip_proc.stderr

    # Правка конфига не разрешается через ALLOW_TEST_CHANGES_PATHS.
    demo_test.write_text(
        "def test_ok() -> None:\n    assert 1 == 1\n", encoding="utf-8"
    )
    (tmp_path / "server" / "pyproject.toml").write_text("x = 2\n", encoding="utf-8")
    cfg_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=env,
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


def test_guard_allows_issue_move_to_done_and_reject_log_newline(tmp_path: Path) -> None:
    """Перенос тикета в issues/done/ и дописывание в REJECT_LOG.md разрешены."""
    _init_git_repo(tmp_path)
    issues_dir = tmp_path / "server" / "issues" / "done"
    issues_dir.mkdir(parents=True)
    issue_file = tmp_path / "server" / "issues" / "0001-demo.md"
    issue_file.write_text("# Demo\n", encoding="utf-8")
    (issues_dir / ".gitkeep").write_text("", encoding="utf-8")
    reject_log = tmp_path / "server" / "REJECT_LOG.md"
    reject_log.write_text(
        "| Дата | Ветка | Класс | Суть | Статус |\n|---|---|---|---|---|\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add issue and log"], cwd=tmp_path, check=True
    )

    subprocess.run(
        ["git", "mv", "server/issues/0001-demo.md", "server/issues/done/0001-demo.md"],
        cwd=tmp_path,
        check=True,
    )
    # Дописывание строки без/с завершающим \n не даёт ложного срабатывания.
    reject_log.write_text(
        reject_log.read_text(encoding="utf-8")
        + "| 2026-11-30 | b | `other` | msg | open |",
        encoding="utf-8",
    )
    assert find_guard_violations(tmp_path, "server/", None) == []

    # Изменение существующей строки блокируется без ALLOW_PROTECTED_PATHS.
    reject_log.write_text(
        "| Дата | Ветка | Класс | Суть | Статус |\n|---|---|---|---|\n",
        encoding="utf-8",
    )
    violations = find_guard_violations(tmp_path, "server/", None)
    assert any("REJECT_LOG.md" in v for v in violations)


def test_audit_prep_flags_unknown_open_reject_class(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """audit_prep помечает открытые записи с классом вне закрытого списка."""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "quality").mkdir()
    (tmp_path / "quality" / "vulture_whitelist.py").write_text("", encoding="utf-8")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "deployment").mkdir()
    (tmp_path / "start.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "REJECT_LOG.md").write_text(
        "| Дата | Ветка/Задача | Класс ошибки | Суть | Статус |\n"
        "|---|---|---|---|---|\n"
        "| 2026-11-30 | t1 | `unknown-legacy-class` | d1 | open |\n"
        "| 2026-11-30 | t2 | `security` | d2 | open |\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_prep, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)

    snap = audit_prep.build_audit_snapshot(sys.executable)
    assert "`unknown-legacy-class`: всего=1, open=1 [UNKNOWN CLASS]" in snap
    assert "`security`: всего=1, open=1\n" in snap


def test_guard_dot_paths_rename_bypass_and_baseline_zero_growth(
    tmp_path: Path,
) -> None:
    """Dot-пути, rename теста с skip/моком и zero-growth quality_baseline.json."""
    _init_git_repo(tmp_path)
    (tmp_path / "server" / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    baseline = tmp_path / "server" / "quality" / "quality_baseline.json"
    baseline.write_text(
        '{"ruff": {"src/app.py": {"E501": 2}}, "file_sizes": {"src/app.py": 410}}',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "add gitignore and baseline"],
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

    # 2. Рост baseline блокируется даже с ALLOW_PROTECTED_PATHS, снижение разрешено.
    baseline.write_text(
        '{"ruff": {"src/app.py": {"E501": 3}}, "file_sizes": {"src/app.py": 410}}',
        encoding="utf-8",
    )
    bl_env = dict(
        clean_env, ALLOW_PROTECTED_PATHS="server/quality/quality_baseline.json"
    )
    bl_grow = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=bl_env,
        check=False,
    )
    assert bl_grow.returncode == 1
    assert "zero-growth" in bl_grow.stderr

    baseline.write_text(
        '{"ruff": {"src/app.py": {"E501": 1}}, "file_sizes": {"src/app.py": 410}}',
        encoding="utf-8",
    )
    bl_shrink = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=bl_env,
        check=False,
    )
    assert bl_shrink.returncode == 0
    subprocess.run(
        ["git", "checkout", "--", "server/quality/quality_baseline.json"],
        cwd=tmp_path,
        check=True,
    )

    # 3. Переименование теста (R) с ALLOW_TEST_CHANGES_PATHS не обходит skip и моки.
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
    ren_env = dict(
        clean_env,
        ALLOW_TEST_CHANGES_PATHS=(
            "server/tests/routes/test_demo.py,server/tests/routes/test_renamed.py"
        ),
    )
    ren_proc = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=ren_env,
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


def test_collect_weak_test_findings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ловит слабые проверки status_code и молчаливый None в _wait_for_* с stop_when."""
    import weak_test_checks

    e2e_dir = tmp_path / "tests" / "routes"
    e2e_dir.mkdir(parents=True)
    unit_dir = tmp_path / "src" / "api" / "tests"
    unit_dir.mkdir(parents=True)
    (tmp_path / "src" / "tests").mkdir(parents=True)

    (tmp_path / "tests" / "helpers.py").write_text(
        "def check_ok(ok: bool, resp) -> None:\n"
        "    assert ok and resp.status_code in (200, 401)\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "conftest.py").write_text(
        "def _wait_for_boot(stop_when=None, /) -> bool | None:\n" "    return True\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "tests" / "helpers.py").write_text(
        "def check_all(responses) -> None:\n"
        "    assert all(r.status_code in (200, 401) for r in responses)\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "conftest.py").write_text(
        "async def _wait_for_async(stop_when=None) -> bool:\n"
        "    while True:\n"
        "        if stop_when():\n"
        "            break\n",
        encoding="utf-8",
    )
    (e2e_dir / "test_sample.py").write_text(
        "from typing import Optional\n"
        "import pytest\n\n"
        "def test_bad_membership(resp) -> None:\n"
        "    assert resp.status_code in (200, 401)\n\n"
        "def test_bad_or(resp, ok: bool) -> None:\n"
        "    assert (resp.status_code == 200 or resp.status_code == 401) and ok\n\n"
        "def test_bad_reversed_or(resp) -> None:\n"
        "    assert 200 == resp.status_code or 401 == resp.status_code\n\n"
        "def test_bad_nested_or(resp, ok: bool) -> None:\n"
        "    assert (resp.status_code == 200 or ok) or resp.status_code == 401\n\n"
        "def test_ok(resp) -> None:\n"
        "    assert resp.status_code == 200\n\n"
        "def wait_for_public(stop_when=None) -> None:\n"
        "    return\n\n"
        "def _wait_for_state(stop_when=None) -> None:\n"
        "    if stop_when is not None and stop_when():\n"
        "        return\n\n"
        "def _wait_for_opt(stop_when=None) -> Optional[bool]:\n"
        "    return True\n\n"
        "def _wait_for_str_ann(stop_when=None) -> 'bool | None':\n"
        "    return True\n\n"
        "def _wait_for_ifexp(stop_when=None) -> bool:\n"
        "    return None if stop_when() else True\n\n"
        "def _wait_for_fallthrough(stop_when=None) -> bool:\n"
        "    if stop_when():\n"
        "        return False\n\n"
        "def _wait_for_if_else(stop_when=None) -> bool:\n"
        "    if stop_when is not None and stop_when():\n"
        "        return False\n"
        "    else:\n"
        "        return True\n\n"
        "def _wait_for_with(stop_when=None) -> bool:\n"
        "    with ctx():\n"
        "        return True\n\n"
        "def _wait_for_try_else(stop_when=None) -> bool:\n"
        "    try:\n"
        "        work()\n"
        "    except RuntimeError:\n"
        "        return False\n"
        "    else:\n"
        "        return True\n\n"
        "def _wait_for_pytest_fail(stop_when=None) -> bool:\n"
        "    if stop_when is not None and stop_when():\n"
        "        return False\n"
        "    pytest.fail('timeout')\n\n"
        "def _wait_for_no_stop() -> None:\n"
        "    return\n\n"
        "def _wait_for_nested(stop_when=None) -> bool:\n"
        "    def _inner() -> None:\n"
        "        return None\n"
        "    _inner()\n"
        "    return True\n",
        encoding="utf-8",
    )
    (unit_dir / "test_unit.py").write_text(
        "def _wait_for_other(stop_when=None) -> bool | None:\n"
        "    if stop_when is not None:\n"
        "        return None\n"
        "    return True\n",
        encoding="utf-8",
    )

    assert weak_test_checks.collect_weak_test_findings() == []

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(weak_test_checks, "SERVER_ROOT", tmp_path)
    findings = weak_test_checks.collect_weak_test_findings(tmp_path)
    joined = "\n".join(findings)

    assert len(findings) == 15, findings
    assert "tests/helpers.py:2" in joined
    assert "tests/conftest.py:1" in joined
    assert "src/tests/helpers.py:2" in joined
    assert "src/conftest.py:1" in joined
    assert "test_sample.py:5" in joined
    assert "test_sample.py:8" in joined
    assert "test_sample.py:11" in joined
    assert "test_sample.py:14" in joined
    assert "test_sample.py:19" in joined
    assert "test_sample.py:22" in joined
    assert "test_sample.py:26" in joined
    assert "test_sample.py:29" in joined
    assert "test_sample.py:32" in joined
    assert "test_sample.py:35" in joined
    assert "test_unit.py:1" in joined
    assert "test_ok" not in joined
    assert "_wait_for_if_else" not in joined
    assert "_wait_for_with" not in joined
    assert "_wait_for_try_else" not in joined
    assert "_wait_for_pytest_fail" not in joined
    assert "_wait_for_no_stop" not in joined
    assert "_wait_for_nested" not in joined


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
        "tests/routes/utils.py",
        "tests/routes/sub/helper.py",
        "src/db/tests/helpers.py",
        "src/tests/sub/utils.py",
        "src/conftest.py",
        "src/db/conftest.py",
    ):
        assert is_existing_test_file(expected_true), expected_true
    for expected_false in (
        "src/tests_utils.py",
        "tests_extra/utils.py",
        "tests/README.md",
        "quality/tests/test_quality_scripts.py",
    ):
        assert not is_existing_test_file(expected_false), expected_false

    _init_git_repo(tmp_path)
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

    clean_helper.write_text(
        'def make_name() -> str:\n    return "changed"\n', encoding="utf-8"
    )
    violations_edit = find_guard_violations(tmp_path, "server/", None)
    assert any(
        "изменена или удалена строка старого теста" in v
        and "tests/routes/clean_utils.py" in v
        for v in violations_edit
    ), violations_edit

    assert (
        find_guard_violations(
            tmp_path,
            "server/",
            None,
            allowed_test_changes={"tests/routes/clean_utils.py"},
        )
        == []
    )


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
        "from src import mod\nx = 1  # noqa\n" + ("y = 2\n" * 405),
        encoding="utf-8",
    )

    monkeypatch.setattr(quality_checks, "SERVER_ROOT", tmp_path)
    monkeypatch.setattr(cycle_check, "SERVER_ROOT", tmp_path)

    prod_files = quality_checks.iter_source_files(include_tests=False)
    all_files = quality_checks.iter_source_files(include_tests=True)
    assert conftest_path not in prod_files
    assert conftest_path in all_files

    assert collect_file_size_findings() == {}
    assert cycle_check.find_import_cycles() == []

    suppressions = collect_suppression_findings()
    assert any(f.file == "src/conftest.py" for f in suppressions), suppressions
