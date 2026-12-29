"""
Единая точка разбора и валидации входных данных REST API (Parse, don't validate)
на базе нативного Pydantic v2 с маппингом `ValidationError` в RFC 9457 Problem
Details. См. decisions/0025-native-pydantic-and-drop-options-schema.md.
"""

from __future__ import annotations

from enum import Enum
import re
from typing import Literal, TypeVar, get_args, get_origin

from flask import Response, request
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo
from pydantic_core import ErrorDetails

from .. import request_status
from ..db.article import SerializedJson
from .errors import enforce_max_content_length, problem_response, read_request_data
from .schemas.base import PATTERN_REASONS, StrictBodyModel, unwrap_annotation
from .text_rules import (
    MAX_JSON_DEPTH,
    escape_pointer_segment,
    is_valid_text,
    unexpected_body_errors,
    unknown_field_error,
    unknown_query_errors,
)

TModel = TypeVar("TModel", bound=BaseModel)

_TYPE_LABELS: dict[object, str] = {
    str: "str",
    int: "int",
    bool: "bool",
    dict: "dict",
    list: "list",
}

_SCALAR_TYPE_ERROR_LABELS: dict[str, str] = {
    "string_type": "str",
    "int_type": "int",
    "int_parsing": "int",
    "bool_type": "bool",
    "bool_parsing": "bool",
    "dict_type": "dict",
    "model_type": "dict",
    "list_type": "list",
}


def error_response(
    error_type: request_status.ErrorType,
    msg: str,
    errors: list[dict[str, str]] | None = None,
) -> Response:
    """Строит HTTP-ответ с ошибкой заданного вида в формате Problem Details."""
    return problem_response(request_status.Status.error(error_type, msg, errors=errors))


def _annotation_type_label(ann: object) -> str:
    """Возвращает короткое имя ожидаемого типа для сообщений об ошибках."""
    unwrapped = unwrap_annotation(ann)
    if unwrapped in _TYPE_LABELS:
        return _TYPE_LABELS[unwrapped]
    origin = get_origin(unwrapped)
    if origin in _TYPE_LABELS:
        return _TYPE_LABELS[origin]
    if origin is Literal:
        args = get_args(unwrapped)
        if args and type(args[0]) in _TYPE_LABELS:
            return _TYPE_LABELS[type(args[0])]
        return "value"
    if isinstance(unwrapped, type):
        if issubclass(unwrapped, BaseModel):
            return "dict"
        if issubclass(unwrapped, Enum):
            if issubclass(unwrapped, str):
                return "str"
            if issubclass(unwrapped, int):
                return "int"
    return "value"


def _find_field_by_key(model_cls: type[BaseModel], key: str) -> FieldInfo | None:
    """Ищет FieldInfo по имени поля или его alias."""
    if key in model_cls.model_fields:
        return model_cls.model_fields[key]
    for field_info in model_cls.model_fields.values():
        if field_info.alias == key:
            return field_info
    return None


def _resolve_loc_annotation(
    model_cls: type[BaseModel], loc: tuple[int | str, ...]
) -> object:
    """Находит аннотацию типа конечного поля/элемента по `loc` из Pydantic."""
    current: object = model_cls
    for part in loc:
        unwrapped = unwrap_annotation(current)
        if isinstance(part, int):
            if get_origin(unwrapped) is list:
                args = get_args(unwrapped)
                current = args[0] if args else object
            else:
                return object
        elif isinstance(unwrapped, type) and issubclass(unwrapped, BaseModel):
            field_info = _find_field_by_key(unwrapped, part)
            if field_info is None:
                return object
            current = field_info.annotation
        else:
            return object
    return current


def _allowed_values_for_loc(
    model_cls: type[BaseModel], loc: tuple[int | str, ...]
) -> list[object] | None:
    """Извлекает список допустимых значений из `Literal` или `Enum` по `loc`."""
    unwrapped = unwrap_annotation(_resolve_loc_annotation(model_cls, loc))
    if get_origin(unwrapped) is Literal:
        return list(get_args(unwrapped))
    if isinstance(unwrapped, type) and issubclass(unwrapped, Enum):
        return [member.value for member in unwrapped]
    return None


def _format_loc_pointer(loc: tuple[int | str, ...]) -> tuple[str, bool]:
    """Строит RFC 6901 JSON Pointer для `loc` (включая индекс элемента списка,
    например `/tags/1`) и определяет, относится ли ошибка к элементу плоского
    списка примитивов (для сохранения формулировки `detail`).
    См. decisions/0031-list-item-json-pointer-index.md.
    """
    if not loc:
        return "", False
    is_list_item = len(loc) == 2 and isinstance(loc[0], str) and isinstance(loc[1], int)
    segments: list[str] = []
    for part in loc:
        text = str(part)
        if not is_valid_text(text):
            return "", False
        segments.append(escape_pointer_segment(text))
    return "/" + "/".join(segments), is_list_item


def _map_single_error(model_cls: type[BaseModel], err: ErrorDetails) -> dict[str, str]:
    """Преобразует одну ошибку Pydantic `ErrorDetails` в `{"pointer", "detail"}`."""
    loc = err.get("loc", ())
    err_type = err.get("type", "")
    ctx = err.get("ctx") or {}

    if err_type == "extra_forbidden" and loc:
        key = str(loc[-1])
        prefix_parts = [str(part) for part in loc[:-1]]
        prefix = (
            "/" + "/".join(escape_pointer_segment(p) for p in prefix_parts)
            if prefix_parts and all(is_valid_text(p) for p in prefix_parts)
            else ""
        )
        return unknown_field_error(key, prefix=prefix)

    pointer, is_list_item = _format_loc_pointer(loc)
    detail = _map_error_detail(
        model_cls,
        loc,
        err_type,
        err.get("msg", ""),
        ctx,
        is_list_item,
        err.get("input"),
    )
    return {"pointer": pointer, "detail": detail}


def _map_constraint_error(
    err_type: str,
    ctx: dict[str, object],
    is_list_item: bool,
) -> str | None:
    """Формирует сообщение для ограничений длины и числовых границ."""
    prefix = "items must" if is_list_item else "must"
    if err_type == "string_too_short":
        return f"{prefix} be at least {ctx.get('min_length')} characters"
    if err_type == "string_too_long":
        return f"{prefix} be at most {ctx.get('max_length')} characters"
    if err_type == "too_short":
        min_len = ctx.get("min_length")
        unit = "item" if min_len == 1 else "items"
        return f"must contain at least {min_len} {unit}"
    if err_type == "too_long":
        max_len = ctx.get("max_length")
        if is_list_item:
            return f"items must be at most {max_len} characters"
        return f"must contain at most {max_len} items"
    if err_type == "greater_than_equal":
        return f"{prefix} be at least {ctx.get('ge')}"
    if err_type == "less_than_equal":
        return f"{prefix} be at most {ctx.get('le')}"
    return None


def _map_error_detail(
    model_cls: type[BaseModel],
    loc: tuple[int | str, ...],
    err_type: str,
    raw_msg: str,
    ctx: dict[str, object],
    is_list_item: bool,
    raw_input: object = None,
) -> str:
    """Формирует человекочитаемый `detail` для одного `ErrorDetails`."""
    if err_type == "missing":
        return "is required"
    if err_type in ("null_not_allowed", "is_instance_of"):
        target_ann = _resolve_loc_annotation(model_cls, loc)
        unwrapped = unwrap_annotation(target_ann)
        if (
            err_type == "is_instance_of"
            and isinstance(unwrapped, type)
            and issubclass(unwrapped, Enum)
            and any(type(raw_input) is type(member.value) for member in unwrapped)
        ):
            return f"must be one of {[member.value for member in unwrapped]}"
        label = _annotation_type_label(target_ann)
        return f"must contain {label}" if is_list_item else f"must be {label}"
    if err_type in _SCALAR_TYPE_ERROR_LABELS:
        label = _SCALAR_TYPE_ERROR_LABELS[err_type]
        return f"must contain {label}" if is_list_item else f"must be {label}"
    constraint_msg = _map_constraint_error(err_type, ctx, is_list_item)
    if constraint_msg is not None:
        return constraint_msg
    if err_type in ("literal_error", "enum"):
        allowed = _allowed_values_for_loc(model_cls, loc)
        if allowed is not None:
            return f"must be one of {allowed}"
        return raw_msg
    if err_type == "string_pattern_mismatch":
        pattern = ctx.get("pattern")
        reason = (
            PATTERN_REASONS.get(pattern, "invalid format")
            if isinstance(pattern, str)
            else "invalid format"
        )
        if is_list_item and not reason.startswith("items "):
            return f"items {reason}"
        return reason
    if err_type == "string_unicode" and not loc:
        return "unknown field name must be valid Unicode text"
    if err_type == "value_error":
        prefix = "Value error, "
        return raw_msg[len(prefix) :] if raw_msg.startswith(prefix) else raw_msg
    return raw_msg


def _map_pydantic_error(
    model_cls: type[BaseModel], exc: ValidationError
) -> list[dict[str, str]]:
    """Преобразует Pydantic `ValidationError` в список `[{"pointer", "detail"}]`."""
    mapped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for err in exc.errors():
        item = _map_single_error(model_cls, err)
        key = (item["pointer"], item["detail"])
        if key not in seen:
            seen.add(key)
            mapped.append(item)
    return mapped


def validate_model(
    model_cls: type[TModel],
    data: dict[str, object],
    extra_errors: list[dict[str, str]] | None = None,
) -> tuple[TModel | None, list[dict[str, str]]]:
    """Валидирует и парсит словарь в типизированную Pydantic-модель."""
    serialized_fields: dict[str, SerializedJson] = {}
    try:
        parsed = model_cls.model_validate(
            data, context={"serialized_json": serialized_fields}
        )
    except ValidationError as exc:
        errors = _map_pydantic_error(model_cls, exc) + (extra_errors or [])
        return None, errors
    except RecursionError:
        return None, [
            {
                "pointer": "",
                "detail": f"must not exceed {MAX_JSON_DEPTH} nesting levels",
            }
        ]
    if extra_errors:
        return None, list(extra_errors)
    if isinstance(parsed, StrictBodyModel) and serialized_fields:
        parsed.set_serialized_json_fields(serialized_fields)
    return parsed, []


def parse_body(model_cls: type[TModel]) -> tuple[TModel | None, Response | None]:
    """Читает JSON-тело запроса, валидирует его и возвращает типизированную модель."""
    # Приоритет 413 > 400 > 422 (см. decisions/0011 и decisions/0030):
    # даже при прямом вызове без @log_request превышение MAX_CONTENT_LENGTH
    # по Content-Length отклоняется с 413 до проверки Content-Type и чтения потока.
    # Для не-JSON Content-Type без превышения Content-Length (включая chunked)
    # поток не вычитывается и сразу возвращается 400 /errors/bad-request.
    enforce_max_content_length()
    if not request.is_json:
        return None, error_response(
            request_status.ErrorType.BadRequest,
            "Request body must be a JSON object",
        )
    read_request_data()
    try:
        body = request.get_json(silent=True)
    except RecursionError:
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=[
                {
                    "pointer": "",
                    "detail": f"must not exceed {MAX_JSON_DEPTH} nesting levels",
                }
            ],
        )
    if not isinstance(body, dict):
        return None, error_response(
            request_status.ErrorType.BadRequest,
            "Request body must be a JSON object",
        )
    str_body = {str(key): value for key, value in body.items()}
    parsed, errors = validate_model(model_cls, str_body, unknown_query_errors())
    if errors:
        detail = (
            model_cls.validation_detail(errors)
            if issubclass(model_cls, StrictBodyModel)
            else None
        ) or "Wrong request parameters structure"
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            detail,
            errors=errors,
        )
    return parsed, None


# Каноническая ASCII-запись целого числа для query-параметров: `0` либо
# опциональный `-` с ведущей ненулевой ASCII-цифрой и остальными ASCII-цифрами.
# Используется с `fullmatch` (в отличие от `^...$`, который допускает финальный `\n`),
# чтобы исключить пробелы, управляющие символы, `_`, `+`, ведущие нули (`0010`),
# `-0` и не-ASCII цифры (`١٠`, `１０`), выравнивая строгость с `bool` в query
# и `strict=True` в JSON-теле.
_STRICT_ASCII_INT_RE = re.compile(r"0|-?[1-9][0-9]*")


def parse_query_value(value: str, type_name: str) -> int | bool | str:
    """Приводит строку из query-строки к ожидаемому типу (int, bool, str)."""
    if type_name == "bool":
        if value == "true":
            return True
        if value == "false":
            return False
        return value
    if type_name == "int":
        if _STRICT_ASCII_INT_RE.fullmatch(value) is None:
            return value
        try:
            return int(value)
        except ValueError:
            return value
    return value


def _query_scalar_kind(ann: object) -> str:
    """Определяет целевой тип приведения для скалярного query-значения."""
    label = _annotation_type_label(ann)
    if label in ("bool", "int"):
        return label
    return "str"


def _query_field_kind(field_info: FieldInfo) -> tuple[bool, str]:
    """Определяет, является ли query-поле списком, и тип его скалярных значений."""
    unwrapped = unwrap_annotation(field_info.annotation)
    if get_origin(unwrapped) is list:
        args = get_args(unwrapped)
        item_kind = _query_scalar_kind(args[0]) if args else "str"
        return True, item_kind
    return False, _query_scalar_kind(unwrapped)


def _extract_query_data(
    model_cls: type[BaseModel],
) -> tuple[dict[str, object], set[str], list[dict[str, str]]]:
    """Собирает словарь из query-строки и фиксирует дубликаты скалярных параметров."""
    data: dict[str, object] = {}
    duplicate_names: set[str] = set()
    duplicate_errors: list[dict[str, str]] = []
    for name, field_info in model_cls.model_fields.items():
        key = field_info.alias or name
        if key not in request.args:
            continue
        values = request.args.getlist(key)
        is_list, scalar_kind = _query_field_kind(field_info)
        if is_list:
            data[key] = [parse_query_value(v, scalar_kind) for v in values]
        elif len(values) > 1:
            duplicate_names.add(key)
            duplicate_errors.append(
                {"pointer": f"/{key}", "detail": "must not be repeated"}
            )
        else:
            data[key] = parse_query_value(values[0], scalar_kind)
    for key in request.args:
        if key not in data and key not in duplicate_names:
            data[key] = request.args[key]
    return data, duplicate_names, duplicate_errors


def parse_query(model_cls: type[TModel]) -> tuple[TModel | None, Response | None]:
    """Читает query-строку, валидирует её и возвращает типизированную модель."""
    data, duplicate_names, duplicate_errors = _extract_query_data(model_cls)
    extra_errors = duplicate_errors + unexpected_body_errors()
    try:
        parsed = model_cls.model_validate(data)
    except ValidationError as exc:
        raw_errors = _map_pydantic_error(model_cls, exc)
        filtered = [
            err
            for err in raw_errors
            if err["pointer"].lstrip("/") not in duplicate_names
        ]
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=filtered + extra_errors,
        )
    if extra_errors:
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=extra_errors,
        )
    return parsed, None


def require_no_params() -> Response | None:
    """Проверяет, что в запросе нет ни query-параметров, ни тела запроса."""
    errors = unknown_query_errors() + unexpected_body_errors()
    if errors:
        return error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=errors,
        )
    return None


def validate_path_text(name: str, value: str) -> Response | None:
    """Проверяет строковый path-параметр на отсутствие NUL-байта и валидный UTF-8.

    Path-параметры передаются из Werkzeug напрямую в обработчик, минуя
    Pydantic-модели; проверка закрывает обход глобального запрета `\\x00`
    (см. decisions/0007-input-rules.md).
    """
    if not is_valid_text(value):
        return error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=[{"pointer": f"/{name}", "detail": "must be valid Unicode text"}],
        )
    return None
