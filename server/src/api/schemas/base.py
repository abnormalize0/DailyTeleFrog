"""
Базовые типы, конфигурация Pydantic-моделей и нативные валидаторы доменных
ограничений REST API (единый источник правды для валидации и OpenAPI 3.1).
См. decisions/0025-native-pydantic-and-drop-options-schema.md.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from enum import Enum
import types
from typing import Annotated, Protocol, Union, get_args, get_origin

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    field_validator,
)
from pydantic_core import PydanticCustomError

from ...db import scheme
from ...db.article import SerializedJson
from ..text_rules import (
    MAX_JSON_DEPTH,
    contains_invalid_text,
    contains_non_finite_float,
    exceeds_max_depth,
    has_edge_whitespace,
    is_blank,
    is_valid_text,
    serialize_valid_json,
)

JsonObject = dict[str, JsonValue]

# Предел колонки TEXT в MySQL. Проверяем на границе API, потому что запись
# большего значения падает с ошибкой БД (500).
TEXT_MAX_BYTES = 65_535
# Предел колонки MEDIUMTEXT (scheme.Article.body).
ARTICLE_BODY_MAX_BYTES = 16_777_215

# Однострочные поля не должны принимать ASCII-управляющие символы (\x00-\x1f, \x7f).
# Якоря `^...$` обязательны: `Field(pattern=...)` в Pydantic v2 и JSON Schema
# проверяет совпадение по подстроке (`search`), а не `fullmatch`.
NO_CONTROL_CHARS_PATTERN = r"^[^\x00-\x1f\x7f]+$"
NO_CONTROL_CHARS_REASON = "must not contain control characters"


def _col_length(column: object) -> int:
    """Извлекает длину колонки String(n) из SQLAlchemy-модели с проверкой типа."""
    col_type = getattr(column, "type", None)
    length = getattr(col_type, "length", None)
    if not isinstance(length, int):
        raise TypeError(f"Expected int length for column {column!r}, got {length!r}")
    return length


USERNAME_MAX_LENGTH = _col_length(scheme.User.username)
NICKNAME_MAX_LENGTH = _col_length(scheme.User.nickname)
EMAIL_MAX_LENGTH = _col_length(scheme.User.email)
AVATAR_MAX_LENGTH = _col_length(scheme.User.avatar)
DESCRIPTION_MAX_LENGTH = _col_length(scheme.User.description)
ARTICLE_TITLE_MAX_LENGTH = _col_length(scheme.Article.title)
COMMENT_TEXT_MAX_LENGTH = _col_length(scheme.Comment.text)
TAG_MAX_LENGTH = _col_length(scheme.ArticleTag.tag_name)

USERNAME_PATTERN = r"^[a-z0-9_-]+$"
USERNAME_PATTERN_REASON = "must contain only lowercase Latin letters, digits, _ and -"
EMAIL_PATTERN = r"^[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+$"
EMAIL_PATTERN_REASON = "must be a valid email address"
AVATAR_PATTERN = r"^[^\x00-\x1f\x7f]*$"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128

# Единый защитный потолок длины строковых полей аутентификации и проверки
# текущего пароля (login/refresh/logout, удаление аккаунта, смена email/пароля).
# Нужен из-за глобального MAX_CONTENT_LENGTH = 20 MB (для articles.body), чтобы
# многомегабайтные строки не доходили до hashlib/PBKDF2 и MySQL, при этом не
# раскрывая форматные ограничения и не ломая вход старых аккаунтов.
# См. decisions/0007-input-rules.md.
AUTH_FIELD_MAX_LENGTH = 1024

# Таблица человекочитаемых причин для `string_pattern_mismatch` в `validation.py`,
# чтобы не загрязнять `openapi.json` нестандартным ключом `pattern_reason`.
PATTERN_REASONS: dict[str, str] = {
    USERNAME_PATTERN: USERNAME_PATTERN_REASON,
    EMAIL_PATTERN: EMAIL_PATTERN_REASON,
    NO_CONTROL_CHARS_PATTERN: NO_CONTROL_CHARS_REASON,
    AVATAR_PATTERN: NO_CONTROL_CHARS_REASON,
}


def make_not_blank_validator(
    *,
    max_length: int | None = None,
    item_level: bool = False,
) -> Callable[[object], object]:
    """Создаёт `BeforeValidator`, запрещающий пустые и невидимые строки.

    Выполняется до `Field(pattern=...)`, чтобы строка из пробелов/переводов
    строки (`BLANK_TEXT`) давала `"must not be blank"`, а не ошибку паттерна,
    при этом сохраняя приоритет проверки типа, UTF-8/NUL и `max_length`.
    """

    def _validate(value: object) -> object:
        if not isinstance(value, str):
            return value
        if not is_valid_text(value):
            raise ValueError("must be valid Unicode text")
        if max_length is not None and len(value) > max_length:
            return value
        if is_blank(value):
            raise ValueError(
                "items must not be blank" if item_level else "must not be blank"
            )
        return value

    return _validate


def make_no_edge_whitespace_validator(
    *,
    item_level: bool = False,
) -> Callable[[str], str]:
    """Создаёт `AfterValidator`, запрещающий пробельные и невидимые символы по краям.

    Выполняется после `BeforeValidator(not_blank)` и `Field(max_length, pattern)`,
    чтобы сохранить приоритет ошибок `max_length`, `not_blank` и `pattern`.
    См. decisions/0007-input-rules.md.
    """

    def _validate(value: str) -> str:
        if has_edge_whitespace(value):
            raise ValueError(
                "items must not have leading or trailing whitespace"
                if item_level
                else "must not have leading or trailing whitespace"
            )
        return value

    return _validate


class _ValidationInfo(Protocol):
    """Минимальный протокол `pydantic.ValidationInfo` без явного `Any`."""

    @property
    def field_name(self) -> str | None:
        """Имя валидируемого поля модели."""

    @property
    def context(self) -> object:
        """Пользовательский контекст валидации."""


def make_json_object_validator(
    *,
    not_blank: bool = False,
    max_bytes: int | None = None,
) -> BeforeValidator:
    """Создаёт `BeforeValidator` для `dict`-полей с однократной JSON-сериализацией.

    Выполняется после `_StrictInputModel._validate_input_invariants` (где уже
    проверены `exceeds_max_depth` и `contains_non_finite_float`) и до
    рекурсивного разбора `JsonValue`, проверяет NUL/суррогаты, `not_blank` и
    `max_bytes`, а при передаче `context={"serialized_json": ...}` сохраняет
    готовый `SerializedJson`, чтобы не повторять `json.dumps` при записи в БД.
    """

    def _validate(value: object, info: _ValidationInfo) -> object:
        if not isinstance(value, dict):
            return value
        serialized_result = serialize_valid_json(value)
        if serialized_result is None:
            raise ValueError("must be valid Unicode text")
        serialized_str, byte_size = serialized_result
        if not_blank and not value:
            raise ValueError("must not be blank")
        if max_bytes is not None and byte_size > max_bytes:
            raise ValueError(f"must be at most {max_bytes} bytes")
        if isinstance(info.context, dict) and info.field_name:
            bucket = info.context.get("serialized_json")
            if isinstance(bucket, dict):
                bucket[info.field_name] = SerializedJson(serialized_str)
        return value

    return BeforeValidator(_validate)


# Переиспользуемые типы тега: для элементов списка (`POST /articles`), для
# скалярного query-параметра (`/tags/subscription`, `/tags/blacklist`) и для
# фильтров ленты (`GET /articles`: `include_tags`, `exclude_tags`).
# `Field(...)` стоит перед `BeforeValidator`, чтобы ограничения (`max_length`,
# `pattern`) применялись непосредственно к `str` и попадали в JSON Schema, при
# этом `BeforeValidator` выполняется до них, а `AfterValidator` — после них.
# См. decisions/0007-input-rules.md.
TagItem = Annotated[
    str,
    Field(
        max_length=TAG_MAX_LENGTH,
        pattern=NO_CONTROL_CHARS_PATTERN,
        json_schema_extra={"x-not-blank": True, "x-no-edge-whitespace": True},
    ),
    BeforeValidator(
        make_not_blank_validator(max_length=TAG_MAX_LENGTH, item_level=True)
    ),
    AfterValidator(make_no_edge_whitespace_validator(item_level=True)),
]
TagScalar = Annotated[
    str,
    Field(
        max_length=TAG_MAX_LENGTH,
        pattern=NO_CONTROL_CHARS_PATTERN,
        json_schema_extra={"x-not-blank": True, "x-no-edge-whitespace": True},
    ),
    BeforeValidator(
        make_not_blank_validator(max_length=TAG_MAX_LENGTH, item_level=False)
    ),
    AfterValidator(make_no_edge_whitespace_validator(item_level=False)),
]
TagFilterItem = Annotated[
    str,
    Field(json_schema_extra={"x-no-edge-whitespace": True}),
    AfterValidator(make_no_edge_whitespace_validator(item_level=True)),
]


def unwrap_annotation(ann: object) -> object:
    """Снимает обёртки `Optional`, `Annotated` и `NewType` с аннотации типа."""
    current = ann
    while True:
        supertype = getattr(current, "__supertype__", None)
        if supertype is not None:
            current = supertype
            continue
        origin = get_origin(current)
        if origin is Annotated:
            args = get_args(current)
            if args:
                current = args[0]
                continue
        if origin in (Union, types.UnionType):
            non_none = [arg for arg in get_args(current) if arg is not type(None)]
            if len(non_none) == 1:
                current = non_none[0]
                continue
        return current


def _coerce_strict_enum(
    value: object,
    enum_cls: type[Enum],
    *,
    raise_on_invalid: bool = True,
) -> object:
    """Приводит примитив точного типа к `Enum` в `strict=True` без неявных кастов.

    При `raise_on_invalid=False` (для элементов `list[Enum]`) невалидное значение
    оставляется без изменения, чтобы Pydantic провалидировал его на уровне элемента
    с сохранением индекса в `loc`.
    """
    if isinstance(value, enum_cls):
        return value
    if any(type(value) is type(member.value) for member in enum_cls):
        try:
            return enum_cls(value)
        except ValueError:
            if raise_on_invalid:
                raise PydanticCustomError("enum", "invalid enum value") from None
    return value


class _StrictInputModel(BaseModel):
    """Общая база входных моделей API: строгие типы, запрет `null`, NUL и NaN."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        populate_by_name=True,
        allow_inf_nan=False,
    )

    @field_validator("*", mode="before")
    @classmethod
    def _validate_input_invariants(cls, value: object, info: _ValidationInfo) -> object:
        """Проверяет базовые инварианты на входе любого поля до разбора типов.

        При `validate_default=False` (по умолчанию в Pydantic v2) срабатывает
        только для реально переданных ключей, поэтому явный `null` отвергается,
        а опущенные опциональные поля спокойно получают `default=None`.
        """
        if value is None:
            raise PydanticCustomError("null_not_allowed", "null is not allowed")
        if isinstance(value, str):
            if not is_valid_text(value):
                raise ValueError("must be valid Unicode text")
        elif isinstance(value, list):
            if exceeds_max_depth(value):
                raise ValueError(f"must not exceed {MAX_JSON_DEPTH} nesting levels")
            if contains_non_finite_float(value):
                raise ValueError("must not contain NaN or Infinity")
            if contains_invalid_text(value):
                raise ValueError("must be valid Unicode text")
        elif isinstance(value, dict):
            if exceeds_max_depth(value):
                raise ValueError(f"must not exceed {MAX_JSON_DEPTH} nesting levels")
            if contains_non_finite_float(value):
                raise ValueError("must not contain NaN or Infinity")

        # В Pydantic v2 `strict=True` в `model_validate(dict)` требует экземпляр
        # `Enum`, а не его строковое/числовое значение из JSON/query. Приводим
        # только при точном совпадении примитивного типа (без неявных кастов).
        field_info = cls.model_fields.get(info.field_name or "")
        if field_info is not None:
            target = unwrap_annotation(field_info.annotation)
            if isinstance(target, type) and issubclass(target, Enum):
                return _coerce_strict_enum(value, target)
            if get_origin(target) is list and isinstance(value, list):
                item_args = get_args(target)
                item_target = unwrap_annotation(item_args[0]) if item_args else object
                if isinstance(item_target, type) and issubclass(item_target, Enum):
                    return [
                        _coerce_strict_enum(item, item_target, raise_on_invalid=False)
                        for item in value
                    ]
        return value

    @field_validator("*", mode="after")
    @classmethod
    def _validate_plain_dict_unicode(
        cls, value: object, info: _ValidationInfo
    ) -> object:
        """Гарантирует проверку UTF-8/NUL для произвольных `dict`-полей без
        `make_json_object_validator`, не сериализуя повторно уже проверенные поля.
        """
        if not isinstance(value, dict):
            return value
        bucket: dict[str, SerializedJson] | None = None
        if isinstance(info.context, dict):
            raw_bucket = info.context.get("serialized_json")
            if isinstance(raw_bucket, dict):
                bucket = raw_bucket
        if bucket is not None and info.field_name and info.field_name in bucket:
            return value
        serialized_result = serialize_valid_json(value)
        if serialized_result is None:
            raise ValueError("must be valid Unicode text")
        if bucket is not None and info.field_name:
            bucket[info.field_name] = SerializedJson(serialized_result[0])
        return value


class StrictBodyModel(_StrictInputModel):
    """Базовая модель JSON-тела запроса: строгие типы и запрет лишних полей."""

    # Храним уже сериализованные при валидации dict-поля (например, body/preview),
    # чтобы не повторять json.dumps при записи в БД. PrivateAttr не влияет на
    # JSON Schema / OpenAPI и extra="forbid".
    _serialized_json_fields: dict[str, SerializedJson] = PrivateAttr(
        default_factory=dict
    )

    def set_serialized_json_fields(
        self, serialized_fields: Mapping[str, SerializedJson]
    ) -> None:
        """Сохраняет JSON-строки `dict`-полей, уже сериализованные при валидации."""
        self._serialized_json_fields = dict(serialized_fields)

    def get_serialized_json(self, field_name: str) -> SerializedJson | None:
        """Возвращает JSON-строку `dict`-поля, сериализованную при валидации."""
        return self._serialized_json_fields.get(field_name)

    @classmethod
    def validation_detail(cls, errors: list[dict[str, str]]) -> str | None:
        """Возвращает доменный `detail` Problem Details для ошибок модели или `None`.

        Позволяет кросс-полевым `@model_validator` сохранять точный заголовок
        ответа 422 вместо общего `"Wrong request parameters structure"`.
        """
        _ = errors
        return None


class StrictQueryModel(_StrictInputModel):
    """Базовая модель query-параметров: строгие типы и запрет лишних полей."""


class ApiResponseModel(BaseModel):
    """Базовая модель успешного JSON-ответа API."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
