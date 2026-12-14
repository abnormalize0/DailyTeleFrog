"""
Этот файл служит для хранения unit-тестов CLI-точки запуска `start.py`:
проверяет создание вложенной рабочей директории через `os.makedirs(..., exist_ok=True)`
и корректное падение при некорректном пути.
"""

from pathlib import Path

import pytest

import start


def test_start_creates_nested_working_directory_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--working-directory` создаёт вложенные каталоги и допускает повторный запуск."""
    # monkeypatch.chdir восстанавливает исходную рабочую директорию после теста.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MVP_DB_URL_TEST", raising=False)
    nested_dir = tmp_path / "a" / "b" / "c"

    assert not nested_dir.exists()
    with pytest.raises(RuntimeError, match="MVP_DB_URL_TEST is not set"):
        start.main(["-t", "--working-directory", str(nested_dir)])
    assert nested_dir.is_dir()
    assert Path.cwd() == nested_dir

    # Повторный запуск по уже существующему каталогу не падает на os.makedirs.
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match="MVP_DB_URL_TEST is not set"):
        start.main(["-t", "--working-directory", str(nested_dir)])
    assert Path.cwd() == nested_dir


def test_start_rejects_regular_file_as_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Передача файла в `--working-directory` завершается `FileExistsError`."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MVP_DB_URL_TEST", raising=False)
    regular_file = tmp_path / "not_a_dir"
    regular_file.write_text("data", encoding="utf-8")

    with pytest.raises(FileExistsError):
        start.main(["-t", "--working-directory", str(regular_file)])
