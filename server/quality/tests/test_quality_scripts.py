"""
Unit-тесты для скриптов Quality Gate (guard, quality_checks, cycle_check, quality_gate).
Проверяют как позитивные сценарии, так и негативные/граничные случаи без моков.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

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
    """Проверяет работу guard.py с ALLOW_PROTECTED_CHANGES=1 и --allow-protected."""
    _init_git_repo(tmp_path)
    guard_copy = tmp_path / "server" / "quality" / "guard.py"
    guard_copy.write_text(
        Path(quality_checks.SERVER_ROOT / "quality" / "guard.py").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    (tmp_path / "server" / "pyproject.toml").write_text("x = 1\n", encoding="utf-8")

    clean_env = {k: v for k, v in os.environ.items() if k != "ALLOW_PROTECTED_CHANGES"}
    blocked = subprocess.run(
        [sys.executable, str(guard_copy)],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert blocked.returncode == 1

    by_flag = subprocess.run(
        [sys.executable, str(guard_copy), "--allow-protected"],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert by_flag.returncode == 0

    env = dict(clean_env, ALLOW_PROTECTED_CHANGES="1")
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
