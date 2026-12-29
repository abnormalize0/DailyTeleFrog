"""
Единые параметризованные unit-тесты валидации API (`app/api/validation.py`,
`app/api/text_rules.py`, `app/api/schemas/*` и `Int32Converter` в `app/api/shared.py`).

Охватывает все уникальные внутренние ветки (Enum/Literal/NewType/Annotated,
NaN/Infinity, глубину JSON, NUL/суррогаты, JSON Pointer с индексами,
`x-no-edge-whitespace`, блочный `body` и `article_preview`, канонический
ASCII-парсинг целых чисел и границы INT32/INT64) в быстром in-process контуре
без БД и Gunicorn (в том числе для мутационного тестирования `mutmut`).
"""

from __future__ import annotations

from enum import Enum
import math
from typing import Annotated, Literal, NewType

from pydantic import BaseModel, Field
import pytest
from sqlalchemy import Column, Integer
from werkzeug.routing import ValidationError as RoutingValidationError

from app.api import schemas, shared, text_rules, validation
from app.api.schemas.base import (
    AUTH_FIELD_MAX_LENGTH,
    StrictBodyModel,
    StrictQueryModel,
    _col_length,
)
from app.db.article import SerializedJson


class _Color(str, Enum):
    RED = "red"
    BLUE = "blue"


class _Code(int, Enum):
    ONE = 1
    TWO = 2


class _NestedItem(StrictBodyModel):
    label: str
    score: float = 0.0


class _RichBody(StrictBodyModel):
    color: _Color
    codes: list[_Code] = Field(default_factory=list)
    mode: Literal["fast", "slow"] = "fast"
    nested: _NestedItem | None = None
    extra_map: dict[str, object] = Field(default_factory=dict)


class _RichQuery(StrictQueryModel):
    flag: bool | None = None
    color: _Color | None = None
    mode: Literal["a", "b"] | None = None
    nums: list[int] | None = None


def test_text_rules_depth_nul_floats_and_pointer_escaping() -> None:
    assert text_rules.escape_pointer_segment("a~b/c") == "a~0b~1c"
    assert text_rules.is_valid_text("Привет 🐸")
    assert not text_rules.is_valid_text("a\x00b")
    assert not text_rules.is_valid_text("bad\ud800surrogate")
    assert text_rules.serialize_valid_json({"ok": ["text", 1, True]}) is not None
    assert text_rules.serialize_valid_json({"k\x00": 1}) is None
    assert text_rules.serialize_valid_json({"ok": ["a\x00b"]}) is None
    assert text_rules.contains_invalid_text({"bad": ["a\x00b"]})
    assert text_rules.contains_invalid_text({"k\x00": 1})
    assert text_rules.serialize_valid_json({"bad": float("nan")}) is None
    assert text_rules.serialize_valid_json({"bad": "\ud800"}) is None

    # Точная граница MAX_JSON_DEPTH (64) допустима для list и dict, а 65 отклоняется.
    exact_list: object = "leaf"
    exact_dict: object = "leaf"
    for _ in range(text_rules.MAX_JSON_DEPTH):
        exact_list = [exact_list]
        exact_dict = {"d": exact_dict}
    assert not text_rules.exceeds_max_depth(exact_list)
    assert not text_rules.exceeds_max_depth(exact_dict)
    assert text_rules.exceeds_max_depth([exact_list])
    assert text_rules.exceeds_max_depth({"d": exact_dict})

    assert text_rules.contains_non_finite_float({"a": [math.inf]})
    assert text_rules.contains_non_finite_float({"a": [-math.inf]})
    assert text_rules.contains_non_finite_float({float("nan"): 1})
    assert not text_rules.contains_non_finite_float({"a": [1.5, 0.0]})

    # Пустой сегмент с невалидным Unicode возвращает ошибку уровня корня.
    assert text_rules.unknown_field_error("bad\ud800key") == {
        "pointer": "",
        "detail": "unknown field name must be valid Unicode text",
    }


def test_unwrap_annotation_and_column_max_length_guard() -> None:
    from app.api.schemas.base import unwrap_annotation

    UserId = NewType("UserId", int)
    wrapped = Annotated[UserId | None, "meta"]
    assert unwrap_annotation(wrapped) is int

    with pytest.raises(TypeError, match="Expected int length"):
        _col_length(Column("n", Integer))


def test_strict_body_model_enums_nested_floats_depth_and_serialization_bucket() -> None:
    # Готовый Enum и валидные значения принимаются; невалидные дают список допустимых.
    parsed, errors = validation.validate_model(
        _RichBody,
        {
            "color": _Color.RED,
            "codes": [1, _Code.TWO],
            "mode": "fast",
            "nested": {"label": "ok", "score": 2.5},
            "extra_map": {"x": 1},
        },
    )
    assert errors == [] and parsed is not None
    assert parsed.color is _Color.RED and parsed.codes == [_Code.ONE, _Code.TWO]

    _, err_enum = validation.validate_model(
        _RichBody,
        {"color": "green", "codes": [1, 99], "mode": "bad"},
    )
    assert {"pointer": "/color", "detail": "must be one of ['red', 'blue']"} in err_enum
    assert {"pointer": "/codes/1", "detail": "must be one of [1, 2]"} in err_enum
    assert {"pointer": "/mode", "detail": "must be one of ['fast', 'slow']"} in err_enum

    # Не-конечные float, NUL в списке и глубокий dict отклоняются.
    _, err_nan = validation.validate_model(
        _RichBody,
        {"color": "red", "nested": {"label": "ok", "score": float("nan")}},
    )
    assert err_nan == [
        {"pointer": "/nested", "detail": "must not contain NaN or Infinity"}
    ]

    deep_dict: dict[str, object] = {"leaf": 1}
    for _ in range(text_rules.MAX_JSON_DEPTH + 1):
        deep_dict = {"d": deep_dict}
    _, err_depth = validation.validate_model(
        _RichBody,
        {"color": "red", "extra_map": deep_dict},
    )
    assert err_depth == [
        {
            "pointer": "/extra_map",
            "detail": f"must not exceed {text_rules.MAX_JSON_DEPTH} nesting levels",
        }
    ]

    _, err_map_nan = validation.validate_model(
        _RichBody,
        {"color": "red", "extra_map": {"bad": float("inf")}},
    )
    assert err_map_nan == [
        {"pointer": "/extra_map", "detail": "must not contain NaN or Infinity"}
    ]

    # Контекст serialized_json сохраняет предсериализованный body
    # и пропускает повторную сериализацию.
    bucket: dict[str, SerializedJson] = {}
    art = schemas.ArticlesPostRequest.model_validate(
        {
            "title": "Hello",
            "body": [{"type": "text", "content": "ok"}],
            "preview_text": "p",
        },
        context={"serialized_json": bucket},
    )
    assert "body" in bucket
    # Повторный вызов с уже заполненным bucket возвращает значение без пересборки.
    art2 = schemas.ArticlesPostRequest.model_validate(
        {
            "title": "Hello",
            "body": [{"type": "text", "content": "ok"}],
            "preview_text": "p",
        },
        context={"serialized_json": bucket},
    )
    assert art2.title == art.title


def test_parse_query_canonical_ints_bools_enums_and_list_errors() -> None:
    with shared.app.test_request_context("/?flag=true&color=red&mode=a&nums=0&nums=-5"):
        parsed, err = shared.parse_query(_RichQuery)
    assert err is None and parsed is not None
    assert parsed.flag is True and parsed.color is _Color.RED and parsed.nums == [0, -5]

    with shared.app.test_request_context("/?flag=false"):
        parsed_f, err_f = shared.parse_query(_RichQuery)
    assert err_f is None and parsed_f is not None and parsed_f.flag is False

    for bad_query, pointer, detail in (
        ("flag=yes", "/flag", "must be bool"),
        ("nums=1&nums=007", "/nums/1", "must contain int"),
        ("nums=-0", "/nums/0", "must contain int"),
        ("nums=1_0", "/nums/0", "must contain int"),
        ("nums=+1", "/nums/0", "must contain int"),
        ("nums=" + ("9" * 5000), "/nums/0", "must contain int"),
        ("color=pink", "/color", "must be one of ['red', 'blue']"),
    ):
        with shared.app.test_request_context(f"/?{bad_query}"):
            parsed_bad, resp = shared.parse_query(_RichQuery)
        assert parsed_bad is None and resp is not None and resp.status_code == 422
        assert resp.get_json(force=True)["errors"] == [
            {"pointer": pointer, "detail": detail}
        ]


def test_int32_converter_strict_ascii_and_bounds() -> None:
    unsigned = shared._Int32Converter(shared.app.url_map)
    signed = shared._Int32Converter(shared.app.url_map, signed=True)

    assert unsigned.to_python("0") == 0
    assert unsigned.to_python(str(2**31 - 1)) == 2**31 - 1
    assert signed.to_python("-1") == -1
    assert signed.to_python(str(-(2**31))) == -(2**31)

    # Диапазон INT32_MAX (для unsigned) и канонический ASCII-формат проверяет to_python.
    for conv, bad in (
        (unsigned, str(2**31)),
        (unsigned, "001"),
        (unsigned, "-1"),
        (signed, "-0"),
        (signed, "001"),
        (signed, "١٠"),
    ):
        with pytest.raises(RoutingValidationError):
            conv.to_python(bad)

    # Неканонические сегменты URL отсекаются маршрутизатором с 404.
    client = shared.app.test_client()
    for path in ("/articles/001", "/articles/١٠", f"/articles/{2**31}"):
        resp = client.get(path)
        assert resp.status_code == 404


def test_articles_blocks_preview_urls_tags_and_auth_schemas() -> None:
    # Блок heading отклоняет управляющие символы, image/video — не-HTTP(S) URL.
    base_art: dict[str, object] = {
        "title": "Valid Title",
        "preview_text": "Preview",
        "body": [{"type": "text", "content": "Hello\nWorld"}],
        "tags": ["Action RPG"],
    }
    parsed_ok, err_ok = validation.validate_model(schemas.ArticlesPostRequest, base_art)
    assert err_ok == [] and parsed_ok is not None

    for bad_body, expected_pointer, expected_detail in (
        (
            [{"type": "heading", "content": "Line1\nLine2"}],
            "/body/0/content",
            "must not contain control characters",
        ),
        (
            [{"type": "image", "content": "javascript:alert(1)"}],
            "/body/0/content",
            "must be a valid http(s) URL",
        ),
        (
            [{"type": "video", "content": "ftp://example.com/v.mp4"}],
            "/body/0/content",
            "must be a valid http(s) URL",
        ),
        (
            [{"type": "text", "content": "   \u200b  "}],
            "/body/0/content",
            "must not be blank",
        ),
        (
            [{"type": "text", "content": "ok\x00"}],
            "/body",
            "must be valid Unicode text",
        ),
    ):
        _, errs = validation.validate_model(
            schemas.ArticlesPostRequest, {**base_art, "body": bad_body}
        )
        assert errs == [{"pointer": expected_pointer, "detail": expected_detail}]

    # Требуется preview_text или preview_image; оба пустых отклоняются.
    _, err_prev = validation.validate_model(
        schemas.ArticlesPostRequest,
        {"title": "T", "body": [{"type": "text", "content": "ok"}]},
    )
    assert err_prev == [
        {
            "pointer": "/preview_text",
            "detail": "either preview_text or preview_image must be provided",
        }
    ]

    # Крайние пробелы/невидимые символы в тегах и nickname.
    _, err_tag = validation.validate_model(
        schemas.ArticlesPostRequest, {**base_art, "tags": ["ok", " bad"]}
    )
    assert err_tag == [
        {
            "pointer": "/tags/1",
            "detail": "items must not have leading or trailing whitespace",
        }
    ]
    _, err_nick = validation.validate_model(
        schemas.UsersMePatchRequest, {"nickname": "Frog\u200b"}
    )
    assert err_nick == [
        {
            "pointer": "/nickname",
            "detail": "must not have leading or trailing whitespace",
        }
    ]

    # XOR в AuthLoginPostRequest и потолок AUTH_FIELD_MAX_LENGTH (1024).
    _, err_both = validation.validate_model(
        schemas.AuthLoginPostRequest,
        {"username": "alice", "email": "a@b.co", "password": "secret"},
    )
    assert len(err_both) == 2 and err_both[0]["pointer"] == "/username"
    _, err_none = validation.validate_model(
        schemas.AuthLoginPostRequest, {"password": "secret"}
    )
    assert len(err_none) == 2
    _, err_len = validation.validate_model(
        schemas.AuthLoginPostRequest,
        {"username": "a" * (AUTH_FIELD_MAX_LENGTH + 1), "password": "x"},
    )
    assert err_len == [
        {
            "pointer": "/username",
            "detail": f"must be at most {AUTH_FIELD_MAX_LENGTH} characters",
        }
    ]

    # Проверка границ parent и фильтров лент (lower > upper, INT64).
    _, err_rng = validation.validate_model(
        schemas.ArticlesNewGetQuery, {"lower_date": 10, "upper_date": 5}
    )
    assert err_rng == [
        {"pointer": "/lower_date", "detail": "must be less than or equal to upper_date"}
    ]
    _, err_rtg = validation.validate_model(
        schemas.ArticlesPopularGetQuery, {"lower_rating": 5, "upper_rating": 1}
    )
    assert err_rtg == [
        {
            "pointer": "/lower_rating",
            "detail": "must be less than or equal to upper_rating",
        }
    ]

    # Защитная проверка валидатора одиночной строки с невалидным Unicode.
    class _SingleStr(StrictBodyModel):
        val: Annotated[str, Field(max_length=10)]

    _, err_uni = validation.validate_model(_SingleStr, {"val": "bad\ud800text"})
    assert err_uni == [{"pointer": "/val", "detail": "must be valid Unicode text"}]


def test_enforce_max_content_length_boundaries() -> None:
    import io
    from werkzeug.exceptions import ClientDisconnected, RequestEntityTooLarge
    from app.api.errors import enforce_max_content_length, read_request_data

    class _FailingTailStream:
        """Отдаёт ровно `limit` байт, а на контрольном `read(1)` имитирует обрыв."""

        def __init__(self, payload: bytes) -> None:
            self._buf = io.BytesIO(payload)
            self._done = False

        def read(self, size: int = -1) -> bytes:
            if self._done:
                raise OSError("broken chunk terminator")
            chunk = self._buf.read(size)
            if self._buf.tell() == len(self._buf.getvalue()):
                self._done = True
            return chunk

    app_limit = shared.app.config.get("MAX_CONTENT_LENGTH")
    try:
        shared.app.config["MAX_CONTENT_LENGTH"] = 10
        with shared.app.test_request_context(
            "/", method="POST", environ_overrides={"CONTENT_LENGTH": "10"}
        ):
            enforce_max_content_length()
        with (
            shared.app.test_request_context(
                "/", method="POST", environ_overrides={"CONTENT_LENGTH": "11"}
            ),
            pytest.raises(RequestEntityTooLarge),
        ):
            enforce_max_content_length()

        # Потоковое чтение ровно на границе лимита: повторный вызов использует кэш.
        with shared.app.test_request_context(
            "/",
            method="POST",
            environ_overrides={
                "wsgi.input": io.BytesIO(b"0123456789"),
                "wsgi.input_terminated": True,
            },
        ):
            assert read_request_data() == b"0123456789"
            assert read_request_data() == b"0123456789"

        # Потоковое чтение на 1 байт сверх лимита: и первый, и повторный вызов -> 413.
        with shared.app.test_request_context(
            "/",
            method="POST",
            environ_overrides={
                "wsgi.input": io.BytesIO(b"0123456789x"),
                "wsgi.input_terminated": True,
            },
        ):
            with pytest.raises(RequestEntityTooLarge):
                read_request_data()
            with pytest.raises(RequestEntityTooLarge):
                read_request_data()

        # Ошибка ввода-вывода на контрольном read(1) переводится в ClientDisconnected.
        with (
            shared.app.test_request_context(
                "/",
                method="POST",
                environ_overrides={
                    "wsgi.input": _FailingTailStream(b"0123456789"),
                    "wsgi.input_terminated": True,
                },
            ),
            pytest.raises(ClientDisconnected),
        ):
            read_request_data()

        shared.app.config["MAX_CONTENT_LENGTH"] = None
        with shared.app.test_request_context(
            "/",
            method="POST",
            environ_overrides={
                "wsgi.input": io.BytesIO(b"0123456789extra"),
                "wsgi.input_terminated": True,
            },
        ):
            enforce_max_content_length()
            assert read_request_data() == b"0123456789extra"
    finally:
        shared.app.config["MAX_CONTENT_LENGTH"] = app_limit


def test_validation_type_label_fallback_for_nested_model() -> None:
    class _Parent(BaseModel):
        child: _NestedItem

    _, errs = validation.validate_model(_Parent, {"child": "not-an-object"})
    assert errs == [{"pointer": "/child", "detail": "must be dict"}]
