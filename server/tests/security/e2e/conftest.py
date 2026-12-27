"""
Локальные fixtures для e2e-тестов безопасности, атомарности и конкурентности
(`tests/security/e2e/`): включают автозапуск тестового Gunicorn перед каждым
тестом и привязывают `add_user` к HTTP-регистрации (`e2e_add_user`).
"""

import subprocess

import pytest

from tests.helpers import AddUserFixture


@pytest.fixture(autouse=True)
def _autouse_e2e_server(
    server: subprocess.Popen[bytes],
) -> subprocess.Popen[bytes]:
    """Гарантирует поднятый Gunicorn поверх чистой БД для каждого e2e-теста."""
    return server


@pytest.fixture
def add_user(e2e_add_user: AddUserFixture) -> AddUserFixture:
    """Переопределяет `add_user` на HTTP-фабрику регистрации и входа."""
    return e2e_add_user
