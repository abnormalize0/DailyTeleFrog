"""
Этот файл служит для хранения unit-тестов `src/api/shared.py`, `src/api/validation.py`
и `src/api/text_rules.py`: проверки параметров запроса и построения ответов. Запросы
создаются через контекст Flask, поэтому ни сервер, ни БД не нужны: `session=None`
безопасен там, где код не должен идти в БД.
"""

import threading
import time

from flask import Response
from pydantic import BaseModel, Field
from pydantic.fields import FieldInfo
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from src.api import api_info, schemas, shared, text_rules, validation
from src.api.schemas.base import StrictBodyModel, StrictQueryModel, field_meta
from src.conftest import CommitRows
from src.db import auth, rows, scheme
from src.request_status import ErrorType
from src.tests.helpers import user_row


class _NameModel(StrictBodyModel):
    name: str


class _OptionalStrModel(StrictBodyModel):
    opt: str | None = None


class _RequiredIntQuery(StrictQueryModel):
    page: int


class _PageSortQuery(StrictQueryModel):
    page: int
    sort: str | None = None


class _NameOptionalAgeModel(StrictBodyModel):
    name: str
    age: int | None = None


class _AgeModel(StrictBodyModel):
    age: int


class _NameAgeModel(StrictBodyModel):
    name: str
    age: int


class _EmptyModel(StrictBodyModel):
    pass


def test_error_response() -> None:
    errors = [{"pointer": "/title", "detail": "is required"}]

    response = shared.error_response(ErrorType.InvalidParameters, "Bad", errors)

    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == errors


def test_flask_errors_use_problem_details() -> None:
    response = shared.app.test_client().get("/no-such-path")

    assert response.status_code == 404
    assert response.content_type == "application/problem+json"
    assert response.get_json(force=True)["type"] == "about:blank"


def test_flask_method_errors_keep_allow_header() -> None:
    response = shared.app.test_client().post("/static/none", data="")

    assert response.status_code == 405
    assert response.content_type == "application/problem+json"
    assert "GET" in response.headers["Allow"]


def test_get_bearer_token() -> None:
    with shared.app.test_request_context(headers={"Authorization": "Bearer abc"}):
        assert shared.get_bearer_token() == "abc"


def test_get_bearer_token_rejects_other_formats() -> None:
    with shared.app.test_request_context(headers={"Authorization": "Basic abc"}):
        assert shared.get_bearer_token() == ""
    with shared.app.test_request_context():
        assert shared.get_bearer_token() == ""


def test_optional_auth_without_header_is_anonymous() -> None:
    with shared.app.test_request_context():
        assert shared.optional_auth(None) == (None, None)


def test_require_auth_rejects_missing_and_unknown_token(session: Session) -> None:
    for headers in ({}, {"Authorization": "Bearer unknown"}):
        with shared.app.test_request_context(headers=headers):
            username, response = shared.require_auth(session)

        assert username is None
        assert response is not None
        assert response.status_code == 401
        assert response.get_json(force=True)["detail"] == "Missing or invalid token"


def test_optional_auth_rejects_unknown_token(session: Session) -> None:
    # Неверный токен не должен молча превращать запрос в анонимный.
    with shared.app.test_request_context(headers={"Authorization": "Bearer unknown"}):
        username, response = shared.optional_auth(session)

    assert username is None
    assert response is not None
    assert response.status_code == 401


@pytest.mark.parametrize(
    "authorization",
    [
        "",
        "Bearer",
        "Bearer ",
        "Basic abc",
        "bearer abc",
        "invalid",
    ],
)
def test_optional_auth_rejects_malformed_or_empty_header(authorization: str) -> None:
    # Переданный, но пустой или некорректный заголовок Authorization не должен
    # молча переводить запрос в анонимный режим.
    with shared.app.test_request_context(headers={"Authorization": authorization}):
        username, response = shared.optional_auth(None)

    assert username is None
    assert response is not None
    assert response.status_code == 401
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/invalid-token"
    assert problem["detail"] == "Missing or invalid token"


def test_stored_size_counts_bytes_not_characters() -> None:
    assert text_rules.stored_size("жаба") == 8


def test_stored_size_of_dict_matches_stored_json() -> None:
    # Кириллица без \uXXXX и служебные символы JSON: так dict лежит в колонке.
    assert text_rules.stored_size({"a": "я"}) == len('{"a": "я"}'.encode())


def test_check_limits() -> None:
    assert text_rules.check_field_limits("ab", {}, max_len=2) is None
    msg = text_rules.check_field_limits("abc", {}, max_len=2)
    assert msg is not None and "2 characters" in msg
    assert text_rules.check_field_limits("яя", {"max_bytes": 4}) is None
    msg = text_rules.check_field_limits("яя", {"max_bytes": 3})
    assert msg is not None and "3 bytes" in msg
    assert text_rules.check_field_limits(["ab"], {"item_max_length": 2}) is None
    msg = text_rules.check_field_limits(["abc"], {"item_max_length": 2})
    assert msg is not None and "items" in msg


def test_check_limits_min_length() -> None:
    assert text_rules.check_field_limits("abc", {}, min_len=3) is None
    assert (
        text_rules.check_field_limits("ab", {}, min_len=3)
        == "must be at least 3 characters"
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "\t\r\n",
        "\x00\x07\x7f",
        "\u00a0",  # неразрывный пробел
        "\u2003\u3000",  # широкие пробелы
        "\u2028\u2029",  # разделители строк и абзацев
        "\u200b\u200c\u200d\u2060",  # пробелы и соединители нулевой ширины
        "\u00ad",  # мягкий перенос
        "\ufeff",  # BOM
        "\u202e",  # управление направлением текста
        "\u3164\uffa0",  # символы-заполнители хангыля
        "\u2800",  # пустой символ Брайля
        "\ufe0f",  # селектор варианта
        {},
    ],
)
def test_check_limits_blank(value: str | dict[str, object]) -> None:
    assert (
        text_rules.check_field_limits(value, {"not_blank": True}) == "must not be blank"
    )


@pytest.mark.parametrize(
    "value",
    [
        "a",
        " a ",
        "жаба",
        ".",
        "0",
        "🐸",
        "\u200ba\u200b",
        "\U0001fae0",  # эмодзи новее базы Unicode в Python 3.10
        {"block": "text"},
    ],
)
def test_check_limits_not_blank(value: str | dict[str, object]) -> None:
    assert text_rules.check_field_limits(value, {"not_blank": True}) is None


def test_check_limits_item_not_blank() -> None:
    element = {"item_not_blank": True}

    assert text_rules.check_field_limits(["tag", "другой"], element) is None
    assert text_rules.check_field_limits([], element) is None
    for item in ("", "   ", "\u200b"):
        assert (
            text_rules.check_field_limits(["tag", item], element)
            == "items must not be blank"
        )


def test_check_limits_pattern_must_match_whole_value() -> None:
    element = {"pattern": "[a-z]+", "pattern_reason": "must be lowercase"}

    assert text_rules.check_field_limits("abc", element) is None
    # fullmatch: search пропустил бы значение с допустимым куском внутри.
    assert text_rules.check_field_limits("abc1", element) == "must be lowercase"


def test_check_limits_reports_length_before_pattern() -> None:
    element = {"pattern": "[a-z]+", "pattern_reason": "bad format"}

    assert (
        text_rules.check_field_limits("!!!", element, max_len=2)
        == "must be at most 2 characters"
    )


def test_check_limits_item_pattern() -> None:
    element = {
        "item_pattern": "[^\\x00-\\x1f\\x7f]+",
        "item_pattern_reason": "items must not contain control characters",
    }

    assert text_rules.check_field_limits(["ok", "тег 1"], element) is None
    assert text_rules.check_field_limits([], element) is None
    # fullmatch: допустимое начало не должно маскировать управляющий символ в конце.
    assert (
        text_rules.check_field_limits(["ok", "bad\n"], element)
        == "items must not contain control characters"
    )
    assert (
        text_rules.check_field_limits(["ok", "bad\x7f"], element)
        == "items must not contain control characters"
    )


def test_check_limits_reports_item_length_and_blank_before_item_pattern() -> None:
    element = {
        "item_max_length": 2,
        "item_not_blank": True,
        "item_pattern": "[a-z]+",
        "item_pattern_reason": "bad item format",
    }

    assert text_rules.check_field_limits(["\t"], element) == "items must not be blank"
    assert (
        text_rules.check_field_limits(["!!!"], element)
        == "items must be at most 2 characters"
    )


def _field_info(model_cls: type[BaseModel], key: str) -> FieldInfo:
    """Находит описание поля Pydantic-модели по имени или alias."""
    if key in model_cls.model_fields:
        return model_cls.model_fields[key]
    for field_info in model_cls.model_fields.values():
        if field_info.alias == key:
            return field_info
    raise KeyError(key)


def _field_extra(model_cls: type[BaseModel], key: str) -> dict[str, object]:
    """Возвращает словарь json_schema_extra поля Pydantic-модели."""
    extra = _field_info(model_cls, key).json_schema_extra
    return dict(extra) if isinstance(extra, dict) else {}


def _check_model_field(
    model_cls: type[BaseModel], key: str, value: object
) -> str | None:
    """Проверяет значение по ограничениям поля Pydantic-модели."""
    field_info = _field_info(model_cls, key)
    min_len, max_len = validation.extract_length_bounds(field_info)
    return text_rules.check_field_limits(
        value,
        _field_extra(model_cls, key),
        min_len=min_len,
        max_len=max_len,
    )


@pytest.mark.parametrize("value", ["abc", "a_b-c", "a123", "u" * 32])
def test_username_rules_accept(value: str) -> None:
    assert _check_model_field(schemas.UsersPostRequest, "username", value) is None


@pytest.mark.parametrize(
    "value, reason",
    [
        ("", "must be at least 3 characters"),
        ("ab", "must be at least 3 characters"),
        ("u" * 33, "must be at most 32 characters"),
        ("ABC123", "must contain only lowercase Latin letters, digits, _ and -"),
        ("имя", "must contain only lowercase Latin letters, digits, _ and -"),
        ("a b", "must contain only lowercase Latin letters, digits, _ and -"),
        ("a\x00b", "must contain only lowercase Latin letters, digits, _ and -"),
        ("abc\n", "must contain only lowercase Latin letters, digits, _ and -"),
    ],
)
def test_username_rules_reject(value: str, reason: str) -> None:
    assert _check_model_field(schemas.UsersPostRequest, "username", value) == reason


@pytest.mark.parametrize("value", ["a@b.c", "first.last+tag@sub.example.com", "я@б.рф"])
def test_email_rules_accept(value: str) -> None:
    assert _check_model_field(schemas.UsersPostRequest, "email", value) is None


@pytest.mark.parametrize(
    "value",
    [
        "",
        "plain",
        "@b.c",
        "a@",
        "a@b",
        "a@b.",
        "a b@c.d",
        "a@b@c.d",
        "a@b.c\n",
        "a\x00b@c.d",
        "a\x01b@c.d",
        "a@b\x07.c",
        "a@b.c\x1f",
        "a@b.c\x7f",
    ],
)
def test_email_rules_reject(value: str) -> None:
    assert (
        _check_model_field(schemas.UsersPostRequest, "email", value)
        == "must be a valid email address"
    )


@pytest.mark.parametrize("value", ["N", "Жаба 🐸", "two words"])
def test_nickname_rules_accept(value: str) -> None:
    assert _check_model_field(schemas.UsersPostRequest, "nickname", value) is None


@pytest.mark.parametrize(
    "value, reason",
    [
        ("", "must not be blank"),
        ("   ", "must not be blank"),
        ("\u200b", "must not be blank"),
        ("a\x00b", "must not contain control characters"),
        ("a\nb", "must not contain control characters"),
    ],
)
def test_nickname_rules_reject(value: str, reason: str) -> None:
    assert _check_model_field(schemas.UsersPostRequest, "nickname", value) == reason


@pytest.mark.parametrize(
    "model_cls, name",
    [
        (schemas.UsersPostRequest, "password"),
        (schemas.UsersMePasswordPutRequest, "new_password"),
    ],
)
def test_password_rules(model_cls: type[BaseModel], name: str) -> None:
    assert _check_model_field(model_cls, name, "p" * 8) is None
    assert _check_model_field(model_cls, name, "p" * 128) is None
    assert (
        _check_model_field(model_cls, name, "p" * 7) == "must be at least 8 characters"
    )
    assert (
        _check_model_field(model_cls, name, "p" * 129)
        == "must be at most 128 characters"
    )


def test_login_does_not_apply_registration_rules() -> None:
    # Иначе аккаунты со старым коротким паролем не смогли бы войти, а ответ
    # подсказывал бы правила вместо единого "Incorrect login or password".
    for name in schemas.AuthLoginPostRequest.model_fields:
        min_len, _ = validation.extract_length_bounds(
            _field_info(schemas.AuthLoginPostRequest, name)
        )
        assert min_len is None
        assert "pattern" not in _field_extra(schemas.AuthLoginPostRequest, name)


def test_patch_uses_registration_rules() -> None:
    for name in ("nickname", "avatar"):
        patch_extra = _field_extra(schemas.UsersMePatchRequest, name)
        post_extra = _field_extra(schemas.UsersPostRequest, name)

        assert patch_extra["pattern"] == post_extra["pattern"]

    email_put_extra = _field_extra(schemas.UsersMeEmailPutRequest, "email")
    email_post_extra = _field_extra(schemas.UsersPostRequest, "email")
    assert email_put_extra["pattern"] == email_post_extra["pattern"]


def test_article_title_rejects_control_chars() -> None:
    assert (
        _check_model_field(
            schemas.ArticlesPostRequest, "title", "Обычный заголовок 123"
        )
        is None
    )
    for bad in ("a\nb", "a\rb", "a\tb", "a\x01b", "a\x7fb"):
        assert (
            _check_model_field(schemas.ArticlesPostRequest, "title", bad)
            == "must not contain control characters"
        )


@pytest.mark.parametrize(
    "model_cls",
    [schemas.UsersPostRequest, schemas.UsersMePatchRequest],
)
def test_avatar_rules(model_cls: type[BaseModel]) -> None:
    # Пустая строка допустима: позволяет сбросить аватар.
    assert _check_model_field(model_cls, "avatar", "") is None
    assert _check_model_field(model_cls, "avatar", "https://example.com/a.png") is None
    for bad in ("a\nb", "a\tb", "a\x01b", "a\x7fb"):
        assert (
            _check_model_field(model_cls, "avatar", bad)
            == "must not contain control characters"
        )


@pytest.mark.parametrize(
    "model_cls, name",
    [
        (schemas.ArticlesPostRequest, "tags"),
        (schemas.UsersMePatchRequest, "sub-tags"),
        (schemas.UsersMePatchRequest, "blocked-tags"),
    ],
)
def test_tags_reject_control_chars(model_cls: type[BaseModel], name: str) -> None:
    assert "item_pattern" in _field_extra(model_cls, name)
    assert _check_model_field(model_cls, name, ["rpg", "инди-игры"]) is None
    for bad in ("tag\n", "tag\t", "tag\x01", "tag\x7f"):
        assert (
            _check_model_field(model_cls, name, ["ok", bad])
            == "items must not contain control characters"
        )


def test_multiline_fields_allow_newlines_and_tabs() -> None:
    for model_cls, name in (
        (schemas.ArticlesCommentsPostRequest, "text"),
        (schemas.UsersPostRequest, "description"),
        (schemas.UsersMePatchRequest, "description"),
    ):
        assert "pattern" not in _field_extra(model_cls, name)
        assert _check_model_field(model_cls, name, "line1\nline2\r\n\tindented") is None

    for name in ("body", "preview"):
        assert "pattern" not in _field_extra(schemas.ArticlesPostRequest, name)
        assert (
            _check_model_field(
                schemas.ArticlesPostRequest,
                name,
                {"text": "line1\nline2\r\n\tindented"},
            )
            is None
        )


@pytest.mark.parametrize(
    "model_cls, name",
    [
        (schemas.ArticlesPostRequest, "title"),
        (schemas.ArticlesPostRequest, "body"),
        (schemas.ArticlesCommentsPostRequest, "text"),
    ],
)
def test_content_must_not_be_blank(model_cls: type[BaseModel], name: str) -> None:
    assert _field_extra(model_cls, name)["not_blank"]


@pytest.mark.parametrize(
    "model_cls, name",
    [
        (schemas.ArticlesPostRequest, "tags"),
        (schemas.UsersMePatchRequest, "sub-tags"),
        (schemas.UsersMePatchRequest, "blocked-tags"),
    ],
)
def test_tags_must_not_be_blank(model_cls: type[BaseModel], name: str) -> None:
    assert _field_extra(model_cls, name)["item_not_blank"]


def test_collect_field_errors_accepts_valid_data() -> None:
    assert validation.collect_field_errors(_NameModel, {"name": "frog"}) == []


def test_collect_field_errors_required_and_optional() -> None:
    assert validation.collect_field_errors(_NameOptionalAgeModel, {}) == [
        {"pointer": "/name", "detail": "is required"}
    ]
    parsed, errors = validation.validate_model(
        _NameOptionalAgeModel, {"name": "frog", "age": 5}
    )
    assert errors == []
    assert parsed is not None and parsed.age == 5


def test_collect_field_errors_reports_all_errors() -> None:
    errors = validation.collect_field_errors(_NameAgeModel, {"age": "old"})

    assert [error["pointer"] for error in errors] == ["/name", "/age"]


def test_collect_field_errors_does_not_accept_bool_as_int() -> None:
    # isinstance(True, int) истинно, поэтому важно сравнение типов через type().
    assert validation.collect_field_errors(_AgeModel, {"age": True}) == [
        {"pointer": "/age", "detail": "must be int"}
    ]


class _StrFieldModel(StrictBodyModel):
    field: str


class _DictFieldModel(StrictBodyModel):
    field: dict[str, object]


class _ListFieldModel(StrictBodyModel):
    field: list[object]


@pytest.mark.parametrize(
    "model_cls, value",
    [
        (_StrFieldModel, "\ud800"),
        (_DictFieldModel, {"key": "\ud800"}),
        (_DictFieldModel, {"\ud800": "value"}),
        (_DictFieldModel, {"key": ["\ud800"]}),
        (_ListFieldModel, ["\ud800"]),
    ],
)
def test_collect_field_errors_rejects_invalid_unicode(
    model_cls: type[BaseModel], value: object
) -> None:
    # Такое значение проходит проверку типа, а падает уже при записи в БД как 500.
    assert validation.collect_field_errors(model_cls, {"field": value}) == [
        {"pointer": "/field", "detail": "must be valid Unicode text"}
    ]


def test_collect_field_errors_accepts_any_valid_unicode() -> None:
    assert (
        validation.collect_field_errors(_StrFieldModel, {"field": "жаба 🐸 \n\t\r"})
        == []
    )
    # Буквальная последовательность \u0000 (6 символов) — не NUL-байт, допускается.
    assert validation.collect_field_errors(_StrFieldModel, {"field": r"\u0000"}) == []


@pytest.mark.parametrize(
    "model_cls, value",
    [
        (_StrFieldModel, "a\x00b"),
        (_StrFieldModel, "\x00"),
        (_ListFieldModel, ["ok", "a\x00b"]),
        (_DictFieldModel, {"key": "a\x00b"}),
        (_DictFieldModel, {"a\x00b": "value"}),
        (_DictFieldModel, {"key": ["a\x00b"]}),
        (_DictFieldModel, {"key": {"nested": "a\x00b"}}),
    ],
)
def test_collect_field_errors_rejects_nul_bytes(
    model_cls: type[BaseModel], value: object
) -> None:
    assert validation.collect_field_errors(model_cls, {"field": value}) == [
        {"pointer": "/field", "detail": "must be valid Unicode text"}
    ]


def test_parse_query_rejects_nul_bytes() -> None:
    with shared.app.test_request_context("/?name=a%00b"):
        data, response = shared.parse_query(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/name", "detail": "must be valid Unicode text"}
    ]

    class _TagsQuery(StrictQueryModel):
        tags: list[str] = Field(..., json_schema_extra=field_meta(item_type="str"))

    with shared.app.test_request_context("/?tags=ok&tags=a%00b"):
        data_tags, response = shared.parse_query(_TagsQuery)

    assert data_tags is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/tags", "detail": "must be valid Unicode text"}
    ]


def test_collect_field_errors_invalid_unicode_with_byte_limit() -> None:
    # Проверка размера кодирует в UTF-8 и без этой защиты бросила бы исключение.
    class _ByteLimitedStr(StrictBodyModel):
        field: str = Field(..., json_schema_extra=field_meta(max_bytes=9))

    errors = validation.collect_field_errors(_ByteLimitedStr, {"field": "\ud800"})

    assert errors == [{"pointer": "/field", "detail": "must be valid Unicode text"}]


def test_collect_field_errors_list_allowed_values() -> None:
    class _RequestedDataModel(StrictBodyModel):
        requested_data: list[str] = Field(
            ..., json_schema_extra=field_meta(structure=["nickname", "email"])
        )

    assert (
        validation.collect_field_errors(
            _RequestedDataModel, {"requested_data": ["email"]}
        )
        == []
    )
    errors = validation.collect_field_errors(
        _RequestedDataModel, {"requested_data": ["password"]}
    )
    assert errors == [
        {"pointer": "/requested_data", "detail": "must be one of ['nickname', 'email']"}
    ]


def test_collect_field_errors_scalar_allowed_values() -> None:
    class _SortColumnModel(StrictBodyModel):
        sort_column: str | None = Field(
            default=None,
            json_schema_extra=field_meta(allowed=["creation_date", "rating"]),
        )

    assert validation.collect_field_errors(_SortColumnModel, {}) == []
    assert (
        validation.collect_field_errors(_SortColumnModel, {"sort_column": "rating"})
        == []
    )
    for bad_value in ("bogus", ""):
        assert validation.collect_field_errors(
            _SortColumnModel, {"sort_column": bad_value}
        ) == [
            {
                "pointer": "/sort_column",
                "detail": "must be one of ['creation_date', 'rating']",
            }
        ]


def test_collect_field_errors_list_item_type() -> None:
    class _TagsModel(StrictBodyModel):
        tags: list[str] = Field(..., json_schema_extra=field_meta(item_type="str"))

    assert validation.collect_field_errors(_TagsModel, {"tags": ["a"]}) == []
    assert validation.collect_field_errors(_TagsModel, {"tags": [1]}) == [
        {"pointer": "/tags", "detail": "must contain str"}
    ]


def test_collect_field_errors_applies_limits() -> None:
    class _ShortNameModel(StrictBodyModel):
        name: str = Field(..., max_length=2)

    assert validation.collect_field_errors(_ShortNameModel, {"name": "abc"}) == [
        {"pointer": "/name", "detail": "must be at most 2 characters"}
    ]


def test_collect_field_errors_rejects_unknown_fields() -> None:
    assert validation.collect_field_errors(
        _NameOptionalAgeModel, {"name": "frog", "extra": 1}
    ) == [{"pointer": "/extra", "detail": "unknown field"}]
    assert validation.collect_field_errors(_EmptyModel, {"extra": 1}) == [
        {"pointer": "/extra", "detail": "unknown field"}
    ]
    assert validation.collect_field_errors(
        _NameOptionalAgeModel, {"name": "frog", "first": 1, "second": "x"}
    ) == [
        {"pointer": "/first", "detail": "unknown field"},
        {"pointer": "/second", "detail": "unknown field"},
    ]
    assert validation.collect_field_errors(
        _NameOptionalAgeModel, {"age": "old", "extra": 1}
    ) == [
        {"pointer": "/name", "detail": "is required"},
        {"pointer": "/age", "detail": "must be int"},
        {"pointer": "/extra", "detail": "unknown field"},
    ]


def test_parse_body_invalid_unicode_is_422() -> None:
    with shared.app.test_request_context(
        data='{"name": "\\ud800"}', content_type="application/json"
    ):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [
        {"pointer": "/name", "detail": "must be valid Unicode text"}
    ]


def test_parse_body_valid() -> None:
    with shared.app.test_request_context(json={"name": "frog"}):
        parsed, response = shared.parse_body(_NameModel)

    assert response is None
    assert parsed is not None
    assert parsed.name == "frog"


def test_parse_body_accepts_empty_object_for_optional_schema() -> None:
    with shared.app.test_request_context(json={}):
        parsed, response = shared.parse_body(_OptionalStrModel)

    assert response is None
    assert parsed is not None
    assert parsed.opt is None


@pytest.mark.parametrize(
    "model_cls",
    [_NameModel, _OptionalStrModel],
)
@pytest.mark.parametrize(
    "body, content_type",
    [
        ("{broken", "application/json"),
        ("[1, 2]", "application/json"),
        ('"str"', "application/json"),
        ("123", "application/json"),
        ("true", "application/json"),
        ("null", "application/json"),
        ("", "application/json"),
        ('{"name": "frog"}', "text/plain"),
        ('{"name": "frog"}', None),
    ],
)
def test_parse_body_broken_or_non_object_json_is_400(
    model_cls: type[BaseModel], body: str, content_type: str | None
) -> None:
    with shared.app.test_request_context(data=body, content_type=content_type):
        data, response = shared.parse_body(model_cls)

    assert data is None
    assert response is not None
    assert response.status_code == 400
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/bad-request"
    assert problem["detail"] == "Request body must be a JSON object"
    assert "errors" not in problem


def test_parse_query_value() -> None:
    assert validation.parse_query_value("true", "bool") is True
    assert validation.parse_query_value("false", "bool") is False
    assert validation.parse_query_value("yes", "bool") == "yes"
    assert validation.parse_query_value("12", "int") == 12
    assert validation.parse_query_value("abc", "int") == "abc"
    assert validation.parse_query_value("12", "str") == "12"


def test_parse_query_restores_types() -> None:
    class _TypedQuery(StrictQueryModel):
        page: int
        full: bool
        ids: list[int] = Field(..., json_schema_extra=field_meta(item_type="int"))

    with shared.app.test_request_context("/?page=2&full=true&ids=1&ids=2"):
        parsed, response = shared.parse_query(_TypedQuery)

    assert response is None
    assert parsed is not None
    assert parsed.page == 2
    assert parsed.full is True
    assert parsed.ids == [1, 2]


def test_parse_query_rejects_wrong_type() -> None:
    with shared.app.test_request_context("/?page=abc"):
        data, response = shared.parse_query(_RequiredIntQuery)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/page", "detail": "must be int"}
    ]


def test_parse_body_rejects_unknown_fields() -> None:
    with shared.app.test_request_context(json={"name": "frog", "extra": 1}):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": "/extra", "detail": "unknown field"}]

    class _NicknameModel(StrictBodyModel):
        nickname: str | None = None

    with shared.app.test_request_context(json={"nikname": "Vasya"}):
        data_nick, response = shared.parse_body(_NicknameModel)

    assert data_nick is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/nikname", "detail": "unknown field"}
    ]


def test_parse_query_rejects_unknown_fields() -> None:
    with shared.app.test_request_context("/?page=1&sort_by=rating"):
        data, response = shared.parse_query(_RequiredIntQuery)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": "/sort_by", "detail": "unknown field"}]

    with shared.app.test_request_context("/?page=1&foo=1&foo=2&bar=3&empty"):
        data, response = shared.parse_query(_RequiredIntQuery)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/foo", "detail": "unknown field"},
        {"pointer": "/bar", "detail": "unknown field"},
        {"pointer": "/empty", "detail": "unknown field"},
    ]


def test_parse_body_rejects_query_params() -> None:
    with shared.app.test_request_context("/?extra=1", json={"name": "frog"}):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": "/extra", "detail": "unknown field"}]

    # Имя query-параметра может совпадать с полем тела — оно всё равно лишнее.
    with shared.app.test_request_context("/?name=frog", json={"name": "frog"}):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/name", "detail": "unknown field"}
    ]

    # Ошибки тела и query-строки собираются вместе за один запрос.
    with shared.app.test_request_context("/?extra=1", json={}):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/name", "detail": "is required"},
        {"pointer": "/extra", "detail": "unknown field"},
    ]


def test_parse_query_rejects_body() -> None:
    with shared.app.test_request_context("/?page=1", json={"extra": 1}):
        data, response = shared.parse_query(_RequiredIntQuery)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": "/extra", "detail": "unknown field"}]

    for body, content_type in (
        ("{}", "application/json"),
        ("[1, 2]", "application/json"),
        ("{broken", "application/json"),
        ("raw", "text/plain"),
    ):
        with shared.app.test_request_context(
            "/?page=1", data=body, content_type=content_type
        ):
            data, response = shared.parse_query(_RequiredIntQuery)

        assert data is None
        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {"pointer": "", "detail": "request body is not allowed"}
        ]


def test_require_no_params() -> None:
    with shared.app.test_request_context("/"):
        assert shared.require_no_params() is None

    with shared.app.test_request_context("/?extra=1&extra=2"):
        response = shared.require_no_params()

    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/extra", "detail": "unknown field"}
    ]

    with shared.app.test_request_context("/", json={"refresh_token": "abc"}):
        response = shared.require_no_params()

    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/refresh_token", "detail": "unknown field"}
    ]

    for body, content_type in (("{}", "application/json"), ("raw", "text/plain")):
        with shared.app.test_request_context("/", data=body, content_type=content_type):
            response = shared.require_no_params()

        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {"pointer": "", "detail": "request body is not allowed"}
        ]

    with shared.app.test_request_context("/?q=1", json={"b": 2}):
        response = shared.require_no_params()

    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/q", "detail": "unknown field"},
        {"pointer": "/b", "detail": "unknown field"},
    ]


def test_unknown_field_with_invalid_unicode_key() -> None:
    expected = [
        {"pointer": "", "detail": "unknown field name must be valid Unicode text"}
    ]

    assert (
        validation.collect_field_errors(_NameModel, {"name": "frog", "\ud800": 1})
        == expected
    )
    assert (
        validation.collect_field_errors(_NameModel, {"name": "frog", "bad\x00key": 1})
        == expected
    )

    with shared.app.test_request_context(
        data='{"name": "frog", "\\ud800": 1}', content_type="application/json"
    ):
        data, response = shared.parse_body(_NameModel)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == expected

    with shared.app.test_request_context(
        data='{"\\ud800": 1}', content_type="application/json"
    ):
        response = shared.require_no_params()

    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == expected


def test_schema_defaults_return_independent_collections() -> None:
    with shared.app.test_request_context("/?indexes=0"):
        first, first_err = shared.parse_query(schemas.ArticlesGetQuery)
    with shared.app.test_request_context("/?indexes=0"):
        second, second_err = shared.parse_query(schemas.ArticlesGetQuery)

    assert first_err is None and first is not None
    assert second_err is None and second is not None
    assert first.include_tags == []
    assert first.exclude_tags == []
    assert first.include_tags is not first.exclude_tags
    assert first.include_tags is not second.include_tags

    first.include_tags.append("rpg")
    assert first.exclude_tags == []
    assert second.include_tags == []

    class _DefaultDictsModel(StrictBodyModel):
        meta: dict[str, str] = Field(default_factory=dict)
        extra: dict[str, str] = Field(default_factory=dict)

    with shared.app.test_request_context(json={}):
        first_body, first_body_err = shared.parse_body(_DefaultDictsModel)
    with shared.app.test_request_context(json={}):
        second_body, second_body_err = shared.parse_body(_DefaultDictsModel)

    assert first_body_err is None and first_body is not None
    assert second_body_err is None and second_body is not None
    assert first_body.meta == {}
    assert first_body.extra == {}
    assert first_body.meta is not first_body.extra
    assert first_body.meta is not second_body.meta

    first_body.meta["k"] = "v"
    assert first_body.extra == {}
    assert second_body.meta == {}


def test_collect_field_errors_list_max_items_and_item_min() -> None:
    class _IndexesModel(StrictBodyModel):
        indexes: list[int] = Field(
            ...,
            json_schema_extra=field_meta(
                item_type="int",
                item_min=0,
                max_items=10,
            ),
        )

    assert (
        validation.collect_field_errors(
            _IndexesModel, {"indexes": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]}
        )
        == []
    )

    # Повторы тоже учитываются в длине до дедупликации.
    assert validation.collect_field_errors(_IndexesModel, {"indexes": [0] * 11}) == [
        {"pointer": "/indexes", "detail": "must contain at most 10 items"}
    ]

    # item_min == 0 не должен игнорироваться как falsy.
    for bad_indexes in ([-1], [0, -2]):
        assert validation.collect_field_errors(
            _IndexesModel, {"indexes": bad_indexes}
        ) == [{"pointer": "/indexes", "detail": "items must be at least 0"}]

    # Приоритет проверок: длина проверяется раньше минимального значения элементов,
    # а тип элемента — раньше check_field_limits.
    assert validation.collect_field_errors(_IndexesModel, {"indexes": [-1] * 11}) == [
        {"pointer": "/indexes", "detail": "must contain at most 10 items"}
    ]
    assert validation.collect_field_errors(_IndexesModel, {"indexes": ["abc"]}) == [
        {"pointer": "/indexes", "detail": "must contain int"}
    ]


def test_parse_query_articles_indexes_validation() -> None:
    eleven_zeros = "&".join(["indexes=0"] * 11)
    for query, expected_detail in (
        ("/?indexes=-1", "items must be at least 0"),
        ("/?indexes=0&indexes=-2", "items must be at least 0"),
        (f"/?{eleven_zeros}", "must contain at most 10 items"),
    ):
        with shared.app.test_request_context(query):
            data, response = shared.parse_query(schemas.ArticlesGetQuery)

        assert data is None
        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {"pointer": "/indexes", "detail": expected_detail}
        ]


def test_parse_query_rejects_duplicate_scalar_params() -> None:
    with shared.app.test_request_context("/?page=1&page=2"):
        data, response = shared.parse_query(_RequiredIntQuery)

    assert data is None
    assert response is not None
    assert response.status_code == 422
    problem = response.get_json(force=True)
    assert problem["type"] == "/errors/validation"
    assert problem["detail"] == "Wrong request parameters structure"
    assert problem["errors"] == [{"pointer": "/page", "detail": "must not be repeated"}]

    for query, pointer in (
        ("/?indexes=0&sort_column=rating&sort_column=creation_date", "/sort_column"),
        ("/?indexes=0&sort_column=rating&sort_column=a%00b", "/sort_column"),
        ("/?indexes=0&sort_column=a%00b&sort_column=rating", "/sort_column"),
        ("/?indexes=0&upper_date=100&upper_date=bogus", "/upper_date"),
        ("/?indexes=0&upper_date=bogus&upper_date=100", "/upper_date"),
        ("/?indexes=0&include_nonsub=true&include_nonsub=false", "/include_nonsub"),
    ):
        with shared.app.test_request_context(query):
            parsed_art, response = shared.parse_query(schemas.ArticlesGetQuery)

        assert parsed_art is None
        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {"pointer": pointer, "detail": "must not be repeated"}
        ]

    with shared.app.test_request_context("/?name=&name="):
        parsed_name, response = shared.parse_query(_NameModel)

    assert parsed_name is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/name", "detail": "must not be repeated"}
    ]

    # Одновременное дублирование двух разных скалярных параметров.
    with shared.app.test_request_context("/?page=1&sort=rating"):
        parsed_valid_combo, valid_err = shared.parse_query(_PageSortQuery)
    assert valid_err is None
    assert parsed_valid_combo is not None
    assert parsed_valid_combo.page == 1
    assert parsed_valid_combo.sort == "rating"

    with shared.app.test_request_context("/?page=1&page=2&sort=a&sort=b"):
        parsed_combo, response = shared.parse_query(_PageSortQuery)

    assert parsed_combo is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/page", "detail": "must not be repeated"},
        {"pointer": "/sort", "detail": "must not be repeated"},
    ]

    # Дублирование скаляра вместе с ошибкой значения другого присутствующего поля.
    with shared.app.test_request_context(
        "/?indexes=0&sort_column=rating&sort_column=creation_date&upper_date=bogus"
    ):
        parsed_art, response = shared.parse_query(schemas.ArticlesGetQuery)

    assert parsed_art is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/upper_date", "detail": "must be int"},
        {"pointer": "/sort_column", "detail": "must not be repeated"},
    ]

    # Ошибки отсутствующего, неизвестного, дублирующегося параметров и лишнего тела
    # собираются вместе за один запрос.
    with shared.app.test_request_context(
        "/?sort=a&sort=b&extra=1", json={"body_field": 1}
    ):
        parsed_combo, response = shared.parse_query(_PageSortQuery)

    assert parsed_combo is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/page", "detail": "is required"},
        {"pointer": "/extra", "detail": "unknown field"},
        {"pointer": "/sort", "detail": "must not be repeated"},
        {"pointer": "/body_field", "detail": "unknown field"},
    ]

    # Списочные параметры по-прежнему принимают несколько значений.
    with shared.app.test_request_context("/?indexes=0&indexes=1&sort_column=rating"):
        parsed_art, response = shared.parse_query(schemas.ArticlesGetQuery)

    assert response is None
    assert parsed_art is not None
    assert parsed_art.indexes == [0, 1]
    assert parsed_art.sort_column == "rating"


def test_parse_query_articles_filter_lists_max_items() -> None:
    filter_fields = (
        "include_tags",
        "exclude_tags",
        "include_authors",
        "exclude_authors",
    )
    options_by_name = {
        str(item["name"]): item
        for item in api_info.model_to_options_fields(schemas.ArticlesGetQuery, "query")
    }
    for field in filter_fields:
        assert options_by_name[field].get("max_items") == 30

    for field in filter_fields:
        for values in ([f"v{i}" for i in range(31)], ["dup"] * 31):
            query_str = "&".join(["indexes=0", *(f"{field}={v}" for v in values)])
            with shared.app.test_request_context(f"/?{query_str}"):
                parsed, response = shared.parse_query(schemas.ArticlesGetQuery)
            assert parsed is None
            assert response is not None
            assert response.status_code == 422
            assert response.get_json(force=True)["errors"] == [
                {"pointer": f"/{field}", "detail": "must contain at most 30 items"}
            ]

        ok_query_str = "&".join(["indexes=0", *(f"{field}=v{i}" for i in range(30))])
        with shared.app.test_request_context(f"/?{ok_query_str}"):
            parsed, response = shared.parse_query(schemas.ArticlesGetQuery)
        assert response is None
        assert parsed is not None
        assert len(getattr(parsed, field)) == 30


def _wait_for_lock_wait(db_engine: Engine, timeout_s: float = 5.0) -> None:
    """Ждёт, пока другой поток упрётся в блокировку строки (FOR UPDATE) в MySQL."""
    deadline = time.monotonic() + timeout_s
    query = text(
        "SELECT COUNT(*) FROM information_schema.processlist "
        "WHERE ID != CONNECTION_ID() "
        "AND COMMAND = 'Query' "
        "AND INFO LIKE '%FOR UPDATE%'"
    )
    while time.monotonic() < deadline:
        with db_engine.connect() as conn:
            if (conn.execute(query).scalar() or 0) > 0:
                return
        time.sleep(0.01)
    pytest.fail("Timed out waiting for concurrent session to hit FOR UPDATE lock")


def test_require_auth_lock_user_holds_row_lock(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("frog"))
    commit_rows(
        scheme.AccessToken(
            token=auth.hash_token("tok_lock"),
            username="frog",
            expires_at=round(time.time() * 1000) + 60_000,
        )
    )
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session, Session(rc_engine) as probe_session:
        with shared.app.test_request_context(
            headers={"Authorization": "Bearer tok_lock"}
        ):
            username, response = shared.require_auth(rc_session, lock_user=True)

        assert username == "frog"
        assert response is None
        with pytest.raises(OperationalError):
            probe_session.execute(
                text(
                    "SELECT username FROM users "
                    "WHERE username = 'frog' FOR UPDATE NOWAIT"
                )
            )
        rc_session.rollback()


@pytest.mark.parametrize("revocation", ["revoke_tokens", "delete_user"])
def test_require_auth_lock_user_rejects_concurrent_revocation(
    db_engine: Engine, commit_rows: CommitRows, revocation: str
) -> None:
    commit_rows(user_row("frog"))
    commit_rows(
        scheme.AccessToken(
            token=auth.hash_token("tok_race"),
            username="frog",
            expires_at=round(time.time() * 1000) + 60_000,
        )
    )
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    result: dict[str, tuple[str | None, Response | None]] = {}
    errors: list[Exception] = []

    def _run_require_auth() -> None:
        try:
            with Session(rc_engine) as rc_session:
                with shared.app.test_request_context(
                    headers={"Authorization": "Bearer tok_race"}
                ):
                    result["auth"] = shared.require_auth(rc_session, lock_user=True)
                rc_session.rollback()
        except (SQLAlchemyError, RuntimeError) as exc:
            errors.append(exc)

    with Session(rc_engine) as rival_session:
        thread = threading.Thread(target=_run_require_auth)
        try:
            rows.lock_user(rival_session, "frog")
            thread.start()
            _wait_for_lock_wait(db_engine)
            if revocation == "revoke_tokens":
                auth.revoke_all_tokens(rival_session, "frog")
            else:
                user = rival_session.get(scheme.User, "frog")
                assert user is not None
                user.is_deleted = True
            rival_session.commit()
        finally:
            rival_session.rollback()
            if thread.ident is not None:
                thread.join(timeout=10)

    if errors:
        raise errors[0]
    assert not thread.is_alive()
    username, response = result["auth"]
    assert username is None
    assert response is not None
    assert response.status_code == 401
    assert response.get_json(force=True)["detail"] == "Missing or invalid token"


def test_list_fields_max_items_limits() -> None:
    # Проверка, что max_items для requested_data, tags и списков PATCH /users/me
    # отражён в OPTIONS-схемах.
    expected_options = (
        (
            api_info.model_to_options_fields(schemas.UsersMeGetQuery, "query"),
            "requested_data",
            11,
        ),
        (
            api_info.model_to_options_fields(schemas.ArticlesDataGetQuery, "query"),
            "requested_data",
            8,
        ),
        (
            api_info.model_to_options_fields(schemas.CommentsItemGetQuery, "query"),
            "requested_data",
            6,
        ),
        (
            api_info.model_to_options_fields(schemas.ArticlesPostRequest, "body"),
            "tags",
            30,
        ),
        (
            api_info.model_to_options_fields(schemas.UsersMePatchRequest, "body"),
            "sub-tags",
            50,
        ),
        (
            api_info.model_to_options_fields(schemas.UsersMePatchRequest, "body"),
            "blocked-tags",
            50,
        ),
        (
            api_info.model_to_options_fields(schemas.UsersMePatchRequest, "body"),
            "sub-users",
            50,
        ),
        (
            api_info.model_to_options_fields(schemas.UsersMePatchRequest, "body"),
            "blocked-users",
            50,
        ),
    )
    for schema_fields, field_name, expected_limit in expected_options:
        options_by_name = {str(item["name"]): item for item in schema_fields}
        assert options_by_name[field_name].get("max_items") == expected_limit

    # Проверка, что превышение max_items для requested_data отклоняется с 422,
    # а ровно max_items элементов принимается.
    query_cases = (
        (schemas.UsersMeGetQuery, "rating", 11),
        (schemas.ArticlesDataGetQuery, "rating", 8),
        (schemas.CommentsItemGetQuery, "rating", 6),
    )
    for model_cls, valid_item, limit in query_cases:
        too_many = "&".join(f"requested_data={valid_item}" for _ in range(limit + 1))
        with shared.app.test_request_context(f"/?{too_many}"):
            parsed, response = shared.parse_query(model_cls)
        assert parsed is None
        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {
                "pointer": "/requested_data",
                "detail": f"must contain at most {limit} items",
            }
        ]

        at_limit = "&".join(f"requested_data={valid_item}" for _ in range(limit))
        with shared.app.test_request_context(f"/?{at_limit}"):
            parsed, response = shared.parse_query(model_cls)
        assert response is None
        assert parsed is not None
        assert len(parsed.model_dump()["requested_data"]) == limit

    # Проверка max_items для ArticlesPostRequest.tags (30).
    base_article = {
        "title": "Hello",
        "body": {"blocks": []},
        "preview": {},
    }
    with shared.app.test_request_context(
        "/",
        method="POST",
        json={**base_article, "tags": [f"t{i}" for i in range(31)]},
    ):
        parsed_art, response = shared.parse_body(schemas.ArticlesPostRequest)
    assert parsed_art is None
    assert response is not None
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == [
        {"pointer": "/tags", "detail": "must contain at most 30 items"}
    ]

    with shared.app.test_request_context(
        "/",
        method="POST",
        json={**base_article, "tags": [f"t{i}" for i in range(30)]},
    ):
        parsed_art, response = shared.parse_body(schemas.ArticlesPostRequest)
    assert response is None
    assert parsed_art is not None
    assert len(parsed_art.tags) == 30

    # Проверка max_items для списочных полей UsersMePatchRequest (50).
    for field_alias in ("sub-tags", "blocked-tags", "sub-users", "blocked-users"):
        with shared.app.test_request_context(
            "/",
            method="PATCH",
            json={field_alias: [f"v{i}" for i in range(51)]},
        ):
            parsed_patch, response = shared.parse_body(schemas.UsersMePatchRequest)
        assert parsed_patch is None
        assert response is not None
        assert response.status_code == 422
        assert response.get_json(force=True)["errors"] == [
            {"pointer": f"/{field_alias}", "detail": "must contain at most 50 items"}
        ]

        with shared.app.test_request_context(
            "/",
            method="PATCH",
            json={field_alias: [f"v{i}" for i in range(50)]},
        ):
            parsed_patch, response = shared.parse_body(schemas.UsersMePatchRequest)
        assert response is None
        assert parsed_patch is not None
        assert len(getattr(parsed_patch, field_alias.replace("-", "_"))) == 50
