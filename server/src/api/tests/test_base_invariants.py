"""
Unit-тесты граничных инвариантов `_StrictInputModel` (`src/api/schemas/base.py`):
запрет `NaN`/`Infinity` в скалярных `float`, рекурсивная проверка NUL/суррогатов
во вложенных списках и корректный индекс `loc` / список допустимых значений
для `list[Enum]`.
"""

from __future__ import annotations

from enum import Enum

import pytest
from pydantic import Field, JsonValue, ValidationError

from src.api import validation
from src.api.schemas.base import StrictBodyModel


class _ItemKind(str, Enum):
    ALPHA = "alpha"
    BETA = "beta"


class _FloatModel(StrictBodyModel):
    score: float


class _NestedListModel(StrictBodyModel):
    matrix: list[list[str]] = Field(default_factory=list)
    entries: list[dict[str, JsonValue]] = Field(default_factory=list)


class _EnumListModel(StrictBodyModel):
    kinds: list[_ItemKind]


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_strict_input_model_rejects_non_finite_scalar_float(bad_value: float) -> None:
    """Скалярное поле `float` должно отклонять `NaN`, `Infinity` и `-Infinity`."""
    with pytest.raises(ValidationError):
        _FloatModel.model_validate({"score": bad_value})

    parsed, errors = validation.validate_model(_FloatModel, {"score": bad_value})
    assert parsed is None
    assert errors == [
        {"pointer": "/score", "detail": "Input should be a finite number"}
    ]


def test_strict_input_model_accepts_finite_scalar_float() -> None:
    """Конечный `float` принимается без ошибок."""
    parsed, errors = validation.validate_model(_FloatModel, {"score": 3.5})
    assert errors == []
    assert parsed is not None
    assert parsed.score == 3.5


@pytest.mark.parametrize(
    ("payload", "pointer"),
    [
        ({"matrix": [["ok"], ["good", "bad\x00value"]]}, "/matrix"),
        ({"matrix": [["ok"], ["bad\ud800"]]}, "/matrix"),
        ({"entries": [{"ok": "yes"}, {"nested": ["a\x00b"]}]}, "/entries"),
        ({"entries": [{"bad\x00key": "v"}]}, "/entries"),
        ({"entries": [{"nested": {"k": "bad\ud800"}}]}, "/entries"),
    ],
)
def test_strict_input_model_rejects_nested_nul_and_surrogates_in_lists(
    payload: dict[str, object],
    pointer: str,
) -> None:
    """NUL-байт и одиночные суррогаты отклоняются на любой глубине внутри `list`."""
    with pytest.raises(ValidationError):
        _NestedListModel.model_validate(payload)

    parsed, errors = validation.validate_model(_NestedListModel, payload)
    assert parsed is None
    assert errors == [{"pointer": pointer, "detail": "must be valid Unicode text"}]


def test_strict_input_model_accepts_valid_nested_lists() -> None:
    """Корректные вложенные списки строк и словарей проходят валидацию."""
    parsed, errors = validation.validate_model(
        _NestedListModel,
        {"matrix": [["ok", "yes"]], "entries": [{"nested": ["v"]}]},
    )
    assert errors == []
    assert parsed is not None
    assert parsed.matrix == [["ok", "yes"]]
    assert parsed.entries == [{"nested": ["v"]}]


def test_strict_input_model_list_enum_reports_index_and_allowed_values() -> None:
    """Для `list[Enum]` ошибка элемента даёт индекс в pointer и допустимые значения."""
    parsed, errors = validation.validate_model(
        _EnumListModel, {"kinds": ["alpha", "beta"]}
    )
    assert errors == []
    assert parsed is not None
    assert parsed.kinds == [_ItemKind.ALPHA, _ItemKind.BETA]

    bad_parsed, bad_errors = validation.validate_model(
        _EnumListModel, {"kinds": ["alpha", "gamma", 123]}
    )
    assert bad_parsed is None
    assert bad_errors == [
        {"pointer": "/kinds/1", "detail": "must be one of ['alpha', 'beta']"},
        {"pointer": "/kinds/2", "detail": "must contain str"},
    ]
