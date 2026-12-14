"""
Unit-тесты единых хелперов валидации и конфигурации БД (задача 0102):
- `unwrap_annotation` (включая `NewType` поверх `Enum` в `StrictBodyModel`);
- `escape_pointer_segment` (RFC 6901);
- `config.resolve_db_url`;
- вывод `*_DATA_FIELDS` из `Literal`;
- однократный обход `exceeds_max_depth` и `contains_non_finite_float` на `dict`-полях.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
import json
import sys
from types import CodeType, FrameType
from typing import Annotated, NewType, get_args

import pytest

from src import config
from src.api import shared, text_rules, validation
from src.api.schemas.articles import (
    ARTICLE_DATA_FIELDS,
    ArticleDataField,
    ArticlesPostRequest,
)
from src.api.schemas.base import StrictBodyModel, unwrap_annotation
from src.api.schemas.comments import COMMENT_DATA_FIELDS, CommentDataField
from src.api.schemas.users import USER_DATA_FIELDS, UserDataField


class _ItemKind(str, Enum):
    NOTE = "note"
    GUIDE = "guide"


_ItemKindAlias = NewType("_ItemKindAlias", _ItemKind)


class _ModelWithNewTypeEnum(StrictBodyModel):
    kind: Annotated[_ItemKindAlias | None, "meta"] = None


def _count_function_calls(
    action: Callable[[], object],
    tracked_codes: dict[str, CodeType],
    target_value: dict[str, object],
) -> dict[str, int]:
    """Считает вызовы указанных функций для конкретного словаря без моков."""
    code_to_name = {code: name for name, code in tracked_codes.items()}
    counts = {name: 0 for name in tracked_codes}

    def _profiler(frame: FrameType, event: str, _arg: object) -> None:
        if event != "call":
            return
        name = code_to_name.get(frame.f_code)
        if name is None:
            return
        if frame.f_locals.get("value") == target_value:
            counts[name] += 1

    previous = sys.getprofile()
    sys.setprofile(_profiler)
    try:
        action()
    finally:
        sys.setprofile(previous)
    return counts


def test_parse_body_traverses_dict_depth_and_floats_once() -> None:
    """`exceeds_max_depth` и `contains_non_finite_float` обходят `body` ровно 1 раз."""
    body_data: dict[str, object] = {
        "blocks": [{"type": "paragraph", "text": "Привет!", "score": 1.5}]
    }
    preview_data: dict[str, object] = {"summary": "Анонс"}
    raw_payload = json.dumps(
        {
            "title": "Заголовок",
            "body": body_data,
            "preview": preview_data,
            "tags": ["rpg"],
        },
        ensure_ascii=False,
    )

    def _run() -> None:
        with shared.app.test_request_context(
            data=raw_payload, content_type="application/json"
        ):
            parsed, err = validation.parse_body(ArticlesPostRequest)
            assert err is None
            assert parsed is not None

    tracked = {
        "exceeds_max_depth": text_rules.exceeds_max_depth.__code__,
        "contains_non_finite_float": text_rules.contains_non_finite_float.__code__,
    }
    body_counts = _count_function_calls(_run, tracked, body_data)
    preview_counts = _count_function_calls(_run, tracked, preview_data)
    assert body_counts == {"exceeds_max_depth": 1, "contains_non_finite_float": 1}
    assert preview_counts == {"exceeds_max_depth": 1, "contains_non_finite_float": 1}


def test_unwrap_annotation_unwraps_newtype_annotated_and_optional() -> None:
    """`unwrap_annotation` снимает `NewType`, `Annotated` и `Optional`."""
    wrapped = Annotated[_ItemKindAlias | None, "meta"]
    assert unwrap_annotation(wrapped) is _ItemKind

    parsed, errors = validation.validate_model(_ModelWithNewTypeEnum, {"kind": "guide"})
    assert errors == []
    assert parsed is not None
    assert parsed.kind is _ItemKind.GUIDE

    note_parsed, note_errors = validation.validate_model(
        _ModelWithNewTypeEnum, {"kind": "note"}
    )
    assert note_errors == []
    assert note_parsed is not None
    assert note_parsed.kind is _ItemKind.NOTE

    # Негативный сценарий: недопустимое значение NewType(Enum) даёт 422-ошибку.
    bad_parsed, bad_errors = validation.validate_model(
        _ModelWithNewTypeEnum, {"kind": "invalid"}
    )
    assert bad_parsed is None
    assert bad_errors == [
        {"pointer": "/kind", "detail": "must be one of ['note', 'guide']"}
    ]


def test_escape_pointer_segment_follows_rfc_6901() -> None:
    """`escape_pointer_segment` экранирует `~` перед `/` согласно RFC 6901."""
    assert text_rules.escape_pointer_segment("a~b/c~1") == "a~0b~1c~01"
    assert text_rules.unknown_field_error("a/b~c", prefix="/root") == {
        "pointer": "/root/a~1b~0c",
        "detail": "unknown field",
    }


def test_resolve_db_url_returns_env_value_and_validates_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`config.resolve_db_url` читает URL и проверяет режим и наличие env."""
    monkeypatch.setenv("MVP_DB_URL_TEST", "mysql://u:p@localhost/test_db")
    assert config.resolve_db_url("test") == "mysql://u:p@localhost/test_db"

    with pytest.raises(ValueError, match="Unsupported custom_mode: 'staging'"):
        config.resolve_db_url("staging", mode_label="custom_mode")

    monkeypatch.setenv("MVP_DB_URL_PRODUCTION", "")
    with pytest.raises(RuntimeError, match="MVP_DB_URL_PRODUCTION is not set"):
        config.resolve_db_url("production")


def test_requested_data_field_tuples_match_literal_args() -> None:
    """Списки `*_DATA_FIELDS` совпадают с аргументами `Literal`-типов."""
    assert get_args(ArticleDataField) == ARTICLE_DATA_FIELDS
    assert get_args(CommentDataField) == COMMENT_DATA_FIELDS
    assert get_args(UserDataField) == USER_DATA_FIELDS
