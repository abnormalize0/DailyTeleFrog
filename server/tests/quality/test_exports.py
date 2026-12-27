"""
Этот файл служит для проверки полноты и корректности явных `__all__`-экспортов
в пакетах `src.db.scheme` и `src.api.routes`.
"""

from pathlib import Path
from types import ModuleType

import pytest

from src.api import routes
from src.db import scheme


def test_scheme_all_exports_complete_and_valid() -> None:
    """Проверяет, что `src.db.scheme.__all__` содержит `Base` и все ORM-модели.

    Args:
        Нет.

    Returns:
        None.
    """
    assert hasattr(scheme, "__all__")
    exported: object = scheme.__all__
    assert isinstance(exported, list)
    assert len(exported) > 0
    assert all(isinstance(name, str) for name in exported)
    assert len(exported) == len(set(exported))

    for name in exported:
        assert hasattr(scheme, name)

    mapped_models = {mapper.class_.__name__ for mapper in scheme.Base.registry.mappers}
    expected_exports = {"Base", *mapped_models}
    assert set(exported) == expected_exports


def test_routes_all_exports_complete_and_valid() -> None:
    """Проверяет, что `src.api.routes.__all__` перечисляет все подмодули маршрутов.

    Args:
        Нет.

    Returns:
        None.
    """
    assert hasattr(routes, "__all__")
    exported: object = routes.__all__
    assert isinstance(exported, list)
    assert len(exported) > 0
    assert all(isinstance(name, str) for name in exported)
    assert len(exported) == len(set(exported))

    for name in exported:
        attr: object = getattr(routes, name)
        assert isinstance(attr, ModuleType)

    assert routes.__file__ is not None
    routes_dir = Path(routes.__file__).parent
    expected_modules = {
        path.stem for path in routes_dir.glob("*.py") if path.stem != "__init__"
    }
    assert set(exported) == expected_modules


def test_exports_reject_unknown_attribute_lookup() -> None:
    """Проверяет, что несуществующий атрибут не входит в `__all__`
    и вызывает AttributeError.

    Args:
        Нет.

    Returns:
        None.
    """
    assert hasattr(scheme, "__all__")
    assert hasattr(routes, "__all__")
    missing_name = "__nonexistent_export__"
    assert missing_name not in scheme.__all__
    assert missing_name not in routes.__all__

    with pytest.raises(AttributeError):
        getattr(scheme, missing_name)

    with pytest.raises(AttributeError):
        getattr(routes, missing_name)
