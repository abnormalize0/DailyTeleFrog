"""
Построение Pydantic-моделей из legacy-списков описаний полей для совместимости
хелперов `src/api/shared.py` (`check_structure`, `read_body`, `read_query`)
с единым валидатором `validation.py`.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from typing import cast

from pydantic import BaseModel, Field

from .schemas.base import StrictBodyModel, field_meta


def _opt_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _opt_str_list(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [str(item) for item in value]


def _extract_structure_names(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [
        str(item["name"]) for item in value if isinstance(item, dict) and "name" in item
    ]


def model_from_pattern(pattern: Sequence[Mapping[str, object]]) -> type[BaseModel]:
    """Строит Pydantic-модель из legacy-списка описаний полей."""
    annotations: dict[str, object] = {}
    namespace: dict[str, object] = {"__annotations__": annotations}
    for element in pattern:
        name = str(element["name"])
        py_type = getattr(builtins, str(element["type"]), str)
        is_req = bool(element.get("is_required", False))
        extra = field_meta(
            not_blank=bool(element.get("not_blank", False)),
            max_bytes=_opt_int(element.get("max_bytes")),
            pattern=_opt_str(element.get("pattern")),
            pattern_reason=_opt_str(element.get("pattern_reason")),
            item_type=_opt_str(element.get("item_type")),
            item_min=_opt_int(element.get("item_min")),
            item_max_length=_opt_int(element.get("item_max_length")),
            item_not_blank=bool(element.get("item_not_blank", False)),
            item_pattern=_opt_str(element.get("item_pattern")),
            item_pattern_reason=_opt_str(element.get("item_pattern_reason")),
            max_items=_opt_int(element.get("max_items")),
            allowed=_opt_str_list(element.get("allowed")),
            structure=_extract_structure_names(element.get("structure")),
        )
        min_len = _opt_int(element.get("min_length"))
        max_len = _opt_int(element.get("max_length"))
        annotations[name] = py_type if is_req else (py_type | None)
        if is_req:
            namespace[name] = Field(
                ...,
                min_length=min_len,
                max_length=max_len,
                json_schema_extra=extra or None,
            )
        else:
            namespace[name] = Field(
                default=None,
                min_length=min_len,
                max_length=max_len,
                json_schema_extra=extra or None,
            )
    return cast(
        type[BaseModel],
        type("DynamicPatternModel", (StrictBodyModel,), namespace),
    )
