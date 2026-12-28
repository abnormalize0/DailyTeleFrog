"""
Локальные fixtures для e2e-тестов маршрутов API (`tests/spec/routes/`):
поднимают быстрый сессионный in-process WSGI-сервер (`werkzeug`) с очисткой
таблиц `TRUNCATE` перед каждым тестом (совместимо с `coverage.py` и `mutmut`)
и привязывают `add_user` к HTTP-регистрации (`e2e_add_user`).
"""

import pytest

from tests.helpers import AddUserFixture


@pytest.fixture
def e2e_server(in_process_server: None) -> object:
    """Переключает маршрутные e2e-тесты на быстрый in-process WSGI-сервер."""
    return in_process_server


@pytest.fixture(autouse=True)
def _autouse_e2e_server(e2e_server: object) -> object:
    """Гарантирует готовый in-process WSGI-сервер и чистую БД для каждого теста."""
    return e2e_server


@pytest.fixture
def add_user(e2e_add_user: AddUserFixture) -> AddUserFixture:
    """Переопределяет `add_user` на HTTP-фабрику регистрации и входа."""
    return e2e_add_user
