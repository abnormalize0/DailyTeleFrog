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
    target_value: object,
) -> dict[str, int]:
    """Считает вызовы указанных функций для конкретного значения без моков."""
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
    body_data: list[dict[str, str]] = [{"type": "text", "content": "Привет!"}]
    raw_payload = json.dumps(
        {
            "title": "Заголовок",
            "body": body_data,
            "preview_text": "Анонс",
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
    assert body_counts == {"exceeds_max_depth": 1, "contains_non_finite_float": 1}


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


def test_sort_literals_share_single_definition_and_contract_order() -> None:
    """`ArticlesGetQuery` использует `SortColumn` и `SortDirection` из
    `src.db.article_feed` с сохранением контрактного порядка значений в OpenAPI
    и сообщениях валидации.
    """
    from src.api.schemas.articles import ArticlesGetQuery
    from src.db import article_feed

    assert get_args(article_feed.SortColumn) == ("creation_date", "rating")
    assert get_args(article_feed.SortDirection) == ("descending", "ascending")

    sort_column_ann: object = ArticlesGetQuery.model_fields["sort_column"].annotation
    sort_direction_ann: object = ArticlesGetQuery.model_fields[
        "sort_direction"
    ].annotation
    expected_sort_column: object = article_feed.SortColumn
    expected_sort_direction: object = article_feed.SortDirection
    assert sort_column_ann == expected_sort_column
    assert sort_direction_ann == expected_sort_direction
    assert get_args(sort_column_ann) == get_args(article_feed.SortColumn)
    assert get_args(sort_direction_ann) == get_args(article_feed.SortDirection)

    # Негативный сценарий: недопустимые значения возвращают точный порядок enum.
    with shared.app.test_request_context(
        "/articles?sort_column=unknown&sort_direction=sideways",
        method="GET",
    ):
        parsed, err = validation.parse_query(ArticlesGetQuery)
        assert parsed is None
        assert err is not None
        assert err.status_code == 422
        assert err.get_json()["errors"] == [
            {
                "pointer": "/sort_column",
                "detail": "must be one of ['creation_date', 'rating']",
            },
            {
                "pointer": "/sort_direction",
                "detail": "must be one of ['descending', 'ascending']",
            },
        ]


def test_enforce_max_content_length_boundary_and_unset_limits() -> None:
    """Проверяет единый хелпер `errors.enforce_max_content_length`:
    равный лимиту запрос пропускается, превышение на 1 байт даёт 413 без чтения
    потока, а при отсутствии лимита или `Content-Length` исключение не возникает.
    """
    from flask import Flask
    from werkzeug.exceptions import RequestEntityTooLarge

    from src.api import errors

    class _NoReadStream:
        def read(self, size: int = -1) -> bytes:
            raise AssertionError(f"stream must not be read (size={size})")

        def readline(self, size: int = -1) -> bytes:
            raise AssertionError(f"stream must not be read (size={size})")

    limited_app = Flask(__name__)
    limited_app.config["MAX_CONTENT_LENGTH"] = 128

    # Граница: Content-Length == MAX_CONTENT_LENGTH проходит без ошибки.
    with limited_app.test_request_context(
        "/articles",
        method="POST",
        environ_overrides={
            "wsgi.input": _NoReadStream(),
            "CONTENT_LENGTH": "128",
        },
        headers={"Content-Type": "text/plain"},
    ):
        errors.enforce_max_content_length()

    # Негативный сценарий: Content-Length == MAX_CONTENT_LENGTH + 1 -> 413.
    with (
        limited_app.test_request_context(
            "/articles",
            method="POST",
            environ_overrides={
                "wsgi.input": _NoReadStream(),
                "CONTENT_LENGTH": "129",
            },
            headers={"Content-Type": "text/plain"},
        ),
        pytest.raises(RequestEntityTooLarge),
    ):
        errors.enforce_max_content_length()

    # Отсутствующий Content-Length (например, chunked) не вызывает 413.
    with limited_app.test_request_context(
        "/articles",
        method="POST",
        environ_overrides={"wsgi.input": _NoReadStream()},
        headers={"Content-Type": "text/plain"},
    ):
        errors.enforce_max_content_length()

    # Неограниченное приложение (MAX_CONTENT_LENGTH=None) не вызывает 413.
    unlimited_app = Flask(__name__)
    with unlimited_app.test_request_context(
        "/articles",
        method="POST",
        environ_overrides={
            "wsgi.input": _NoReadStream(),
            "CONTENT_LENGTH": "10000000",
        },
        headers={"Content-Type": "text/plain"},
    ):
        errors.enforce_max_content_length()
