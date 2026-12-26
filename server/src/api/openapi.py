"""
Генератор детерминированной спецификации OpenAPI 3.1.0 из реестра контрактов
и Pydantic-моделей (`server/openapi.json` и `GET /openapi.json`).
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
from pathlib import Path

from pydantic import BaseModel

from ..db.scheme.base import INT32_MAX
from ..request_status import ErrorType
from .errors import ERROR_HTTP_MAP
from .registry import RouteContract, get_contracts
from .schemas.common import (
    ProblemDetails,
    ValidationErrorItem,
    ValidationProblemDetails,
)

_PATH_PARAM_RE = re.compile(
    r"<(?:(?P<conv>[a-zA-Z_]+):)?(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)>"
)


def _flask_path_to_openapi(flask_path: str) -> tuple[str, list[dict[str, object]]]:
    """Преобразует Flask-путь в OpenAPI-путь и список path-параметров."""
    params: list[dict[str, object]] = []

    def _replace(match: re.Match[str]) -> str:
        conv = match.group("conv") or "string"
        name = match.group("name")
        schema: dict[str, object] = (
            {"type": "integer", "minimum": 0, "maximum": INT32_MAX}
            if conv == "int"
            else {"type": "string"}
        )
        params.append(
            {
                "name": name,
                "in": "path",
                "required": True,
                "schema": schema,
            }
        )
        return "{" + name + "}"

    return _PATH_PARAM_RE.sub(_replace, flask_path), params


def _rewrite_defs_refs(
    node: object,
    components: dict[str, object],
    *,
    is_input: bool = False,
) -> object:
    """Переносит `$defs` в `components/schemas` и переписывает `$ref` на него."""
    if isinstance(node, dict):
        defs = node.pop("$defs", None)
        if isinstance(defs, dict):
            for def_name, def_schema in defs.items():
                rewritten = _rewrite_defs_refs(
                    def_schema, components, is_input=is_input
                )
                if isinstance(rewritten, dict):
                    _normalize_schema_properties(rewritten, is_input=is_input)
                components[def_name] = rewritten
        updated: dict[str, object] = {}
        for key, value in node.items():
            if (
                key == "$ref"
                and isinstance(value, str)
                and value.startswith("#/$defs/")
            ):
                ref_name = value[len("#/$defs/") :]
                updated[key] = f"#/components/schemas/{ref_name}"
            else:
                updated[key] = _rewrite_defs_refs(value, components, is_input=is_input)
        return updated
    if isinstance(node, list):
        return [
            _rewrite_defs_refs(item, components, is_input=is_input) for item in node
        ]
    return node


def _strip_nullable_from_property(prop: dict[str, object]) -> dict[str, object]:
    """Убирает `{"type": "null"}` из `anyOf` и `"default": null` у не-nullable поля."""
    updated = dict(prop)
    any_of = updated.get("anyOf")
    if isinstance(any_of, list):
        non_null = [
            item
            for item in any_of
            if not (isinstance(item, dict) and item.get("type") == "null")
        ]
        if len(non_null) == 1 and isinstance(non_null[0], dict):
            updated.pop("anyOf", None)
            updated.update(non_null[0])
        elif len(non_null) < len(any_of):
            updated["anyOf"] = non_null
    if updated.get("default") is None and "default" in updated:
        updated.pop("default")
    return updated


def _normalize_input_property(prop: dict[str, object]) -> dict[str, object]:
    """Приводит JSON Schema входного поля в соответствие с рантайм-контрактом.

    Убирает `{"type": "null"}` из `anyOf` и `"default": null`, так как
    валидатор запросов отвергает явный `null`.
    """
    return _strip_nullable_from_property(prop)


def _normalize_response_property(prop: dict[str, object]) -> dict[str, object]:
    """Убирает ложный `null` у опциональных полей ответа (кроме nullable_response)."""
    if prop.get("nullable_response"):
        cleaned = dict(prop)
        cleaned.pop("nullable_response", None)
        cleaned.pop("default", None)
        return cleaned
    if prop.get("default") is None and "default" in prop:
        return _strip_nullable_from_property(prop)
    return prop


def _normalize_schema_properties(
    schema: dict[str, object],
    *,
    is_input: bool = False,
) -> None:
    """Нормализует свойства JSON Schema для входных данных или ответа."""
    props = schema.get("properties")
    if not isinstance(props, dict):
        return
    normalizer = _normalize_input_property if is_input else _normalize_response_property
    schema["properties"] = {
        k: normalizer(v) if isinstance(v, dict) else v for k, v in props.items()
    }


def _register_model_schema(
    model_cls: type[BaseModel],
    components: dict[str, object],
    *,
    is_input: bool = False,
) -> str:
    """Добавляет JSON Schema модели в `components/schemas` и возвращает имя схемы."""
    schema_name = model_cls.__name__
    raw = model_cls.model_json_schema(ref_template="#/components/schemas/{model}")
    cleaned = _rewrite_defs_refs(raw, components, is_input=is_input)
    if isinstance(cleaned, dict):
        _normalize_schema_properties(cleaned, is_input=is_input)
        components[schema_name] = cleaned
    return schema_name


def _build_query_parameters(
    query_model: type[BaseModel],
    components: dict[str, object],
) -> list[dict[str, object]]:
    """Строит список OpenAPI query-параметров из Pydantic-модели.

    Параметры инлайнятся в `paths`, поэтому корневую query-модель не добавляем
    в `components/schemas`, чтобы не оставлять висячих схем без `$ref`.
    Вложенные `$defs` при наличии переносятся в `components/schemas`.
    """
    raw = query_model.model_json_schema(ref_template="#/components/schemas/{model}")
    model_schema = _rewrite_defs_refs(raw, components, is_input=True)
    if not isinstance(model_schema, dict):
        return []
    _normalize_schema_properties(model_schema, is_input=True)
    props = model_schema.get("properties")
    required_list = model_schema.get("required")
    required_set = set(required_list) if isinstance(required_list, list) else set()
    if not isinstance(props, dict):
        return []

    params: list[dict[str, object]] = []
    for name, field_schema in props.items():
        param: dict[str, object] = {
            "name": name,
            "in": "query",
            "required": name in required_set,
            "schema": field_schema,
        }
        if isinstance(field_schema, dict) and field_schema.get("type") == "array":
            param["style"] = "form"
            param["explode"] = True
        params.append(param)
    return params


def _format_error_titles(types: list[ErrorType]) -> str:
    """Формирует детерминированно отсортированный список заголовков ошибок."""
    return ", ".join(ERROR_HTTP_MAP[t][1] for t in sorted(types, key=lambda t: t.name))


def _build_error_responses(contract: RouteContract) -> dict[str, dict[str, object]]:
    """Собирает словарь ответов с ошибками RFC 9457 для операции."""
    error_set = set(contract.error_types)
    if contract.body_model is not None:
        error_set.add(ErrorType.BadRequest)
        error_set.add(ErrorType.InvalidParameters)
    else:
        error_set.add(ErrorType.InvalidParameters)
    if contract.auth in ("required", "optional"):
        error_set.add(ErrorType.InvalidToken)

    by_status: dict[int, list[ErrorType]] = {}
    for err_type in error_set:
        _, _, http_code = ERROR_HTTP_MAP[err_type]
        by_status.setdefault(http_code, []).append(err_type)

    responses: dict[str, dict[str, object]] = {}
    for http_code, types in sorted(by_status.items()):
        schema_ref = (
            "#/components/schemas/ValidationProblemDetails"
            if ErrorType.InvalidParameters in types
            else "#/components/schemas/ProblemDetails"
        )
        titles = _format_error_titles(types)
        response_obj: dict[str, object] = {
            "description": titles,
            "content": {
                "application/problem+json": {
                    "schema": {"$ref": schema_ref},
                }
            },
        }
        if http_code == 429:
            response_obj["headers"] = {
                "Retry-After": {
                    "description": "Seconds until the action can be retried",
                    "schema": {"type": "integer", "minimum": 1},
                }
            }
        responses[str(http_code)] = response_obj
    if contract.body_model is not None:
        responses["413"] = {
            "description": "Request Entity Too Large",
            "content": {
                "application/problem+json": {
                    "schema": {"$ref": "#/components/schemas/ProblemDetails"},
                }
            },
        }
    return responses


def _build_operation(
    contract: RouteContract,
    path_params: list[dict[str, object]],
    components: dict[str, object],
) -> dict[str, object]:
    """Собирает объект OpenAPI Operation для одного контракта."""
    parameters = list(path_params)
    if contract.query_model is not None:
        parameters.extend(_build_query_parameters(contract.query_model, components))

    responses: dict[str, dict[str, object]] = {}
    if contract.success_status == 204 or contract.response_model is None:
        success_resp: dict[str, object] = {"description": "Success"}
    else:
        resp_name = _register_model_schema(contract.response_model, components)
        success_resp = {
            "description": "Success",
            "content": {
                "application/json": {
                    "schema": {"$ref": f"#/components/schemas/{resp_name}"}
                }
            },
        }
    if contract.response_headers:
        success_resp["headers"] = {
            hdr_name: {"description": hdr_desc, "schema": {"type": "string"}}
            for hdr_name, hdr_desc in contract.response_headers
        }
    responses[str(contract.success_status)] = success_resp
    responses.update(_build_error_responses(contract))

    operation: dict[str, object] = {
        "operationId": contract.operation_id,
        "summary": contract.summary,
        "tags": [contract.tag],
        "responses": responses,
    }
    if parameters:
        operation["parameters"] = parameters
    if contract.body_model is not None:
        body_name = _register_model_schema(
            contract.body_model, components, is_input=True
        )
        operation["requestBody"] = {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"$ref": f"#/components/schemas/{body_name}"}
                }
            },
        }
    if contract.auth == "required":
        operation["security"] = [{"BearerAuth": []}]
    elif contract.auth == "optional":
        operation["security"] = [{"BearerAuth": []}, {}]
    return operation


def build_openapi_spec() -> dict[str, object]:
    """Собирает полную OpenAPI 3.1.0 спецификацию из зарегистрированных контрактов."""
    components_schemas: dict[str, object] = {}
    for err_model in (ValidationErrorItem, ProblemDetails, ValidationProblemDetails):
        _register_model_schema(err_model, components_schemas)

    paths: dict[str, dict[str, object]] = {}
    for contract in get_contracts():
        oa_path, path_params = _flask_path_to_openapi(contract.path)
        operation = _build_operation(contract, path_params, components_schemas)
        paths.setdefault(oa_path, {})[contract.method.lower()] = operation

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "DailyTeleFrog API",
            "version": "1.0.0",
            "description": "REST API игровой платформы статей DailyTeleFrog.",
        },
        "paths": paths,
        "components": {
            "schemas": components_schemas,
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                }
            },
        },
    }


def render_openapi_json() -> str:
    """Сериализует OpenAPI 3.1.0 спецификацию в детерминированный JSON."""
    return (
        json.dumps(build_openapi_spec(), indent=2, sort_keys=True, ensure_ascii=False)
        + "\n"
    )


def _main() -> int:
    """Точка входа CLI для записи openapi.json на диск."""
    parser = argparse.ArgumentParser(description="Generate OpenAPI 3.1 specification.")
    parser.add_argument("--write", type=Path, required=True, help="Output file path.")
    args = parser.parse_args()

    # Импорт src.api.api гарантирует регистрацию всех маршрутов и контрактов.
    importlib.import_module("src.api.api")
    args.write.write_text(render_openapi_json(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
