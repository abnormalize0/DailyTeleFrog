"""
Единая точка разбора и валидации входных данных REST API (Parse, don't validate)
на базе Pydantic v2 с точным маппингом ошибок в формат RFC 9457 Problem Details.
"""

from __future__ import annotations

from typing import TypeVar, get_args

from flask import Response, request
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from .. import request_status
from ..db.article import SerializedJson
from .errors import problem_response
from .schemas.base import StrictBodyModel
from .text_rules import (
    MAX_JSON_DEPTH,
    check_field_limits,
    contains_non_finite_float,
    exceeds_max_depth,
    is_valid_text,
    serialize_valid_json,
    unexpected_body_errors,
    unknown_field_error,
    unknown_query_errors,
)

TModel = TypeVar("TModel", bound=BaseModel)

_TYPE_BY_ANNOTATION: dict[object, str] = {
    str: "str",
    int: "int",
    bool: "bool",
    dict: "dict",
    list: "list",
}
_BUILTIN_TYPES: dict[str, type[object]] = {
    "str": str,
    "int": int,
    "bool": bool,
    "dict": dict,
    "list": list,
}


def error_response(
    error_type: request_status.ErrorType,
    msg: str,
    errors: list[dict[str, str]] | None = None,
) -> Response:
    """Строит HTTP-ответ с ошибкой заданного вида в формате Problem Details."""
    return problem_response(request_status.Status.error(error_type, msg, errors=errors))


def _field_extra(field_info: FieldInfo) -> dict[str, object]:
    """Извлекает словарь json_schema_extra из FieldInfo."""
    extra = field_info.json_schema_extra
    return dict(extra) if isinstance(extra, dict) else {}


def field_type_name(field_info: FieldInfo) -> str:
    """Определяет строковое имя базового типа поля для схемы и ошибок."""
    ann = field_info.annotation
    supertype = getattr(ann, "__supertype__", None)
    if supertype is not None:
        ann = supertype
    if ann in _TYPE_BY_ANNOTATION:
        return _TYPE_BY_ANNOTATION[ann]
    origin = getattr(ann, "__origin__", None)
    if origin in _TYPE_BY_ANNOTATION:
        return _TYPE_BY_ANNOTATION[origin]
    args = getattr(ann, "__args__", ())
    non_none = [arg for arg in args if arg is not type(None)]
    if len(non_none) == 1:
        sub = getattr(non_none[0], "__supertype__", None) or non_none[0]
        if sub in _TYPE_BY_ANNOTATION:
            return _TYPE_BY_ANNOTATION[sub]
        sub_origin = getattr(sub, "__origin__", None)
        if sub_origin in _TYPE_BY_ANNOTATION:
            return _TYPE_BY_ANNOTATION[sub_origin]
    raise TypeError(f"Unsupported field annotation: {ann!r}")


def extract_length_bounds(field_info: FieldInfo) -> tuple[int | None, int | None]:
    """Извлекает min_length и max_length из metadata Pydantic FieldInfo."""
    min_len: int | None = None
    max_len: int | None = None
    for meta_item in field_info.metadata:
        min_val = getattr(meta_item, "min_length", None)
        if isinstance(min_val, int):
            min_len = min_val
        max_val = getattr(meta_item, "max_length", None)
        if isinstance(max_val, int):
            max_len = max_val
    return min_len, max_len


def _validate_list_domain(
    pointer: str,
    value: list[object],
    extra: dict[str, object],
) -> dict[str, str] | None:
    """Проверяет допустимые значения (`structure`) и `item_type` для списка."""
    structure = extra.get("structure")
    if isinstance(structure, list) and structure:
        allowed = [
            item["name"]
            for item in structure
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        if allowed and any(item not in allowed for item in value):
            return {"pointer": pointer, "detail": f"must be one of {allowed}"}
    item_type_name = extra.get("item_type")
    if isinstance(item_type_name, str):
        item_type = _BUILTIN_TYPES.get(item_type_name)
        if item_type and any(type(item) is not item_type for item in value):
            return {"pointer": pointer, "detail": f"must contain {item_type_name}"}
    return None


def _validate_single_field(
    pointer: str,
    value: object,
    field_info: FieldInfo,
) -> tuple[dict[str, str] | None, SerializedJson | None]:
    """Проверяет одно присутствующее поле на тип, Unicode, allowed и ограничения.

    Для `dict`-полей сериализует значение в JSON ровно один раз: тот же результат
    используется для проверки UTF-8, лимита `max_bytes` и последующей записи в БД.
    """
    type_name = field_type_name(field_info)
    expected_type = _BUILTIN_TYPES.get(type_name)
    if expected_type is not None and type(value) is not expected_type:
        return {"pointer": pointer, "detail": f"must be {type_name}"}, None
    # Проверяем глубину до `serialize_valid_json` / `is_valid_text` / `model_validate`,
    # чтобы глубоко вложенный JSON не уронил `json.dumps` или `pydantic_core`.
    if exceeds_max_depth(value):
        return {
            "pointer": pointer,
            "detail": f"must not exceed {MAX_JSON_DEPTH} nesting levels",
        }, None
    if contains_non_finite_float(value):
        return {"pointer": pointer, "detail": "must not contain NaN or Infinity"}, None
    serialized_json: SerializedJson | None = None
    byte_size: int | None = None
    if isinstance(value, dict):
        serialized_result = serialize_valid_json(value)
        if serialized_result is None:
            return {"pointer": pointer, "detail": "must be valid Unicode text"}, None
        serialized_str, byte_size = serialized_result
        serialized_json = SerializedJson(serialized_str)
    elif not is_valid_text(value):
        return {"pointer": pointer, "detail": "must be valid Unicode text"}, None
    extra = _field_extra(field_info)
    allowed_scalar = extra.get("allowed")
    if (
        isinstance(allowed_scalar, list)
        and type_name != "list"
        and value not in allowed_scalar
    ):
        return {"pointer": pointer, "detail": f"must be one of {allowed_scalar}"}, None
    if type_name == "list" and isinstance(value, list):
        list_err = _validate_list_domain(pointer, value, extra)
        if list_err is not None:
            return list_err, None
    min_len, max_len = extract_length_bounds(field_info)
    reason = check_field_limits(
        value, extra, min_len=min_len, max_len=max_len, byte_size=byte_size
    )
    if reason is not None:
        return {"pointer": pointer, "detail": reason}, None
    return None, serialized_json


def _collect_field_errors_and_serialized(
    model_cls: type[BaseModel],
    data: dict[str, object],
) -> tuple[list[dict[str, str]], dict[str, SerializedJson]]:
    """Собирает ошибки полей модели и уже сериализованные JSON-строки `dict`-полей."""
    errors: list[dict[str, str]] = []
    serialized_fields: dict[str, SerializedJson] = {}
    known_input_keys: set[str] = set()
    for name, field_info in model_cls.model_fields.items():
        input_key = field_info.alias or name
        known_input_keys.add(input_key)
        pointer = f"/{input_key}"
        if input_key not in data:
            if field_info.is_required():
                errors.append({"pointer": pointer, "detail": "is required"})
            continue
        err, serialized = _validate_single_field(pointer, data[input_key], field_info)
        if err is not None:
            errors.append(err)
        elif serialized is not None:
            serialized_fields[name] = serialized
    for key in data:
        if key not in known_input_keys:
            errors.append(unknown_field_error(key))
    return errors, serialized_fields


def collect_field_errors(
    model_cls: type[BaseModel],
    data: dict[str, object],
) -> list[dict[str, str]]:
    """Собирает все ошибки полей модели и неизвестных ключей."""
    errors, _ = _collect_field_errors_and_serialized(model_cls, data)
    return errors


def _find_field_by_key(model_cls: type[BaseModel], key: str) -> FieldInfo | None:
    """Ищет FieldInfo по имени поля или его alias."""
    if key in model_cls.model_fields:
        return model_cls.model_fields[key]
    for field_info in model_cls.model_fields.values():
        if field_info.alias == key:
            return field_info
    return None


def _map_pydantic_error(
    model_cls: type[BaseModel], exc: ValidationError
) -> list[dict[str, str]]:
    """Преобразует Pydantic ValidationError в формат [{"pointer", "detail"}]."""
    mapped: list[dict[str, str]] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        key = str(loc[0]) if loc else ""
        pointer = f"/{key}" if (key and is_valid_text(key)) else ""
        err_type = err.get("type", "")
        if err_type == "missing":
            mapped.append({"pointer": pointer, "detail": "is required"})
        elif err_type == "extra_forbidden":
            mapped.append(unknown_field_error(key))
        else:
            field_info = _find_field_by_key(model_cls, key)
            type_name = field_type_name(field_info) if field_info else "value"
            mapped.append({"pointer": pointer, "detail": f"must be {type_name}"})
    return mapped


def validate_model(
    model_cls: type[TModel],
    data: dict[str, object],
    extra_errors: list[dict[str, str]] | None = None,
) -> tuple[TModel | None, list[dict[str, str]]]:
    """Валидирует и парсит словарь в типизированную Pydantic-модель."""
    field_errors, serialized_fields = _collect_field_errors_and_serialized(
        model_cls, data
    )
    errors = field_errors + (extra_errors or [])
    if errors:
        return None, errors
    try:
        parsed = model_cls.model_validate(data)
    except ValidationError as exc:
        return None, _map_pydantic_error(model_cls, exc)
    except RecursionError:
        return None, [
            {
                "pointer": "",
                "detail": f"must not exceed {MAX_JSON_DEPTH} nesting levels",
            }
        ]
    if isinstance(parsed, StrictBodyModel) and serialized_fields:
        parsed.set_serialized_json_fields(serialized_fields)
    return parsed, []


def parse_body(model_cls: type[TModel]) -> tuple[TModel | None, Response | None]:
    """Читает JSON-тело запроса, валидирует его и возвращает типизированную модель."""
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
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=errors,
        )
    return parsed, None


def parse_query_value(value: str, type_name: str) -> int | bool | str:
    """Приводит строку из query-строки к ожидаемому типу (int, bool, str)."""
    if type_name == "bool":
        if value == "true":
            return True
        if value == "false":
            return False
        return value
    if type_name == "int":
        try:
            return int(value)
        except ValueError:
            return value
    return value


def _infer_list_item_type(field_info: FieldInfo) -> str:
    """Определяет тип элементов списка из json_schema_extra или аннотации поля."""
    extra = _field_extra(field_info)
    if "item_type" in extra:
        return str(extra["item_type"])
    args = get_args(field_info.annotation)
    if len(args) == 1 and args[0] in _TYPE_BY_ANNOTATION:
        return _TYPE_BY_ANNOTATION[args[0]]
    return "str"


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
        type_name = field_type_name(field_info)
        if type_name == "list":
            item_type = _infer_list_item_type(field_info)
            data[key] = [parse_query_value(v, item_type) for v in values]
        elif len(values) > 1:
            duplicate_names.add(key)
            duplicate_errors.append(
                {"pointer": f"/{key}", "detail": "must not be repeated"}
            )
        else:
            data[key] = parse_query_value(values[0], type_name)
    for key in request.args:
        if key not in data and key not in duplicate_names:
            data[key] = request.args[key]
    return data, duplicate_names, duplicate_errors


def parse_query(model_cls: type[TModel]) -> tuple[TModel | None, Response | None]:
    """Читает query-строку, валидирует её и возвращает типизированную модель."""
    data, duplicate_names, duplicate_errors = _extract_query_data(model_cls)
    raw_errors = collect_field_errors(model_cls, data)
    filtered_errors = [
        err for err in raw_errors if err["pointer"].lstrip("/") not in duplicate_names
    ]
    all_errors = filtered_errors + duplicate_errors + unexpected_body_errors()
    if all_errors:
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=all_errors,
        )
    try:
        parsed = model_cls.model_validate(data)
    except ValidationError as exc:
        return None, error_response(
            request_status.ErrorType.InvalidParameters,
            "Wrong request parameters structure",
            errors=_map_pydantic_error(model_cls, exc),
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
