"""
Базовые типы, конфигурация Pydantic-моделей и общие правила ограничений для
контрактов REST API (единый источник правды для валидации, OpenAPI и OPTIONS).
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, JsonValue, PrivateAttr
from pydantic.config import JsonDict

from ...db import scheme
from ...db.article import SerializedJson

JsonObject = dict[str, JsonValue]

# Предел колонки TEXT в MySQL. Проверяем на границе API, потому что запись
# большего значения падает с ошибкой БД (500).
TEXT_MAX_BYTES = 65_535
# Предел колонки MEDIUMTEXT (scheme.Article.body).
ARTICLE_BODY_MAX_BYTES = 16_777_215

# Однострочные поля не должны принимать ASCII-управляющие символы (\x00-\x1f, \x7f).
NO_CONTROL_CHARS_PATTERN = "[^\\x00-\\x1f\\x7f]+"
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
ARTICLE_TITLE_MAX_LENGTH = _col_length(scheme.Article.title)
TAG_MAX_LENGTH = _col_length(scheme.ArticleTag.tag_name)

USERNAME_PATTERN = "[a-z0-9_-]+"
USERNAME_PATTERN_REASON = "must contain only lowercase Latin letters, digits, _ and -"
EMAIL_PATTERN = (
    "[^@\\s\\x00-\\x1f\\x7f]+@[^@\\s\\x00-\\x1f\\x7f]+\\.[^@\\s\\x00-\\x1f\\x7f]+"
)
EMAIL_PATTERN_REASON = "must be a valid email address"
AVATAR_PATTERN = "[^\\x00-\\x1f\\x7f]*"
TAG_ITEM_PATTERN_REASON = "items must not contain control characters"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


class StrictBodyModel(BaseModel):
    """Базовая модель JSON-тела запроса: строгие типы и запрет лишних полей."""

    model_config = ConfigDict(strict=True, extra="forbid", populate_by_name=True)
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


class StrictQueryModel(BaseModel):
    """Базовая модель query-параметров: строгие типы и запрет лишних полей."""

    model_config = ConfigDict(strict=True, extra="forbid", populate_by_name=True)


class ApiResponseModel(BaseModel):
    """Базовая модель успешного JSON-ответа API."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def field_meta(
    *,
    not_blank: bool = False,
    max_bytes: int | None = None,
    pattern: str | None = None,
    pattern_reason: str | None = None,
    item_type: str | None = None,
    item_min: int | None = None,
    item_max_length: int | None = None,
    item_not_blank: bool = False,
    item_pattern: str | None = None,
    item_pattern_reason: str | None = None,
    max_items: int | None = None,
    allowed: list[str] | None = None,
    structure: list[str] | None = None,
) -> JsonDict:
    """Собирает json_schema_extra для метаданных валидации, OpenAPI и OPTIONS."""
    raw: JsonDict = {
        "not_blank": True if not_blank else None,
        "max_bytes": max_bytes,
        "pattern": pattern,
        "pattern_reason": pattern_reason,
        "item_type": item_type,
        "item_min": item_min,
        "item_max_length": item_max_length,
        "item_not_blank": True if item_not_blank else None,
        "item_pattern": item_pattern,
        "item_pattern_reason": item_pattern_reason,
        "max_items": max_items,
        "allowed": list(allowed) if allowed is not None else None,
        "structure": (
            [{"name": name} for name in structure] if structure is not None else None
        ),
    }
    return {key: val for key, val in raw.items() if val is not None}


TAG_ITEM_EXTRA = field_meta(
    item_type="str",
    item_max_length=TAG_MAX_LENGTH,
    item_not_blank=True,
    item_pattern=NO_CONTROL_CHARS_PATTERN,
    item_pattern_reason=TAG_ITEM_PATTERN_REASON,
)
