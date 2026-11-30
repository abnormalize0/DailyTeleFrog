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
    for script_name in ("guard.py", "guard_checks.py", "quality_checks.py"):
        dst = tmp_path / "server" / "quality" / script_name
        dst.write_text(
            Path(quality_checks.SERVER_ROOT / "quality" / script_name).read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
    guard_copy = tmp_path / "server" / "quality" / "guard.py"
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
