"""
Автогенерация ответов `OPTIONS` из единого реестра контрактов (`registry.py`) и
Pydantic-схем (`schemas/`), без ручного дублирования маршрутов и полей.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from flask import Blueprint, Flask
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from . import registry, schemas, validation

info = Blueprint("info", __name__)

# Фабрики значений по умолчанию для совместимости с legacy-хелпером fill_default.
type_defaults: dict[str, Callable[[], object]] = {
    "int": lambda: None,
    "str": str,
    "list": list,
    "dict": dict,
    "bool": lambda: True,
}

_EXTRA_KEYS = (
    "max_bytes",
    "not_blank",
    "pattern",
    "pattern_reason",
    "item_type",
    "item_min",
    "item_max_length",
    "item_not_blank",
    "item_pattern",
    "item_pattern_reason",
    "max_items",
    "allowed",
    "structure",
)


def _field_to_option_dict(
    name: str,
    field_info: FieldInfo,
    container: str,
) -> dict[str, object]:
    """Преобразует одно поле Pydantic-модели в словарь описания для OPTIONS."""
    item: dict[str, object] = {
        "name": field_info.alias or name,
        "type": validation.field_type_name(field_info),
        "is_required": field_info.is_required(),
        "container": container,
    }
    min_len, max_len = validation.extract_length_bounds(field_info)
    if min_len is not None:
        item["min_length"] = min_len
    if max_len is not None:
        item["max_length"] = max_len
    extra = field_info.json_schema_extra
    if isinstance(extra, dict):
        for key in _EXTRA_KEYS:
            if key in extra:
                item[key] = extra[key]
    return item


def model_to_options_fields(
    model_cls: type[BaseModel],
    container: str,
) -> list[dict[str, object]]:
    """Строит список описаний полей для OPTIONS из Pydantic-модели."""
    return [
        _field_to_option_dict(name, field_info, container)
        for name, field_info in model_cls.model_fields.items()
    ]


# Проекции схем для unit-тестов (единый источник правды — Pydantic-модели).
articles_post = model_to_options_fields(schemas.ArticlesPostRequest, "body")
articles_get = model_to_options_fields(schemas.ArticlesGetQuery, "query")
articles_comments_post = model_to_options_fields(
    schemas.ArticlesCommentsPostRequest, "body"
)
users_post = model_to_options_fields(schemas.UsersPostRequest, "body")
users_me_patch = model_to_options_fields(schemas.UsersMePatchRequest, "body")
users_me_email_put = model_to_options_fields(schemas.UsersMeEmailPutRequest, "body")
users_me_password_put = model_to_options_fields(
    schemas.UsersMePasswordPutRequest, "body"
)
auth_login_post = model_to_options_fields(schemas.AuthLoginPostRequest, "body")


def _build_path_options_payload(
    contracts: list[registry.RouteContract],
) -> dict[str, list[dict[str, object]]]:
    """Строит тело ответа OPTIONS для всех HTTP-методов одного пути."""
    payload: dict[str, list[dict[str, object]]] = {}
    for contract in contracts:
        if contract.body_model is not None:
            fields = model_to_options_fields(contract.body_model, "body")
        elif contract.query_model is not None:
            fields = model_to_options_fields(contract.query_model, "query")
        else:
            fields = []
        payload[contract.method.lower()] = fields
    return payload


def _options_handler(
    response_payload: dict[str, list[dict[str, object]]],
    **_path_params: object,
) -> dict[str, list[dict[str, object]]]:
    """Возвращает заранее собранный OPTIONS-ответ для пути."""
    return response_payload


def register_options_routes(flask_app: Flask) -> None:
    """Динамически регистрирует OPTIONS-маршруты для всех путей из реестра."""
    if "info" in flask_app.blueprints:
        return
    for idx, (path, contracts) in enumerate(registry.contracts_by_path().items()):
        payload = _build_path_options_payload(contracts)
        info.add_url_rule(
            path,
            endpoint=f"options_{idx}",
            view_func=partial(_options_handler, payload),
            methods=["OPTIONS"],
        )
    flask_app.register_blueprint(info)
    for rule in flask_app.url_map.iter_rules():
        if (
            not rule.endpoint.startswith("info.")
            and rule.methods is not None
            and "OPTIONS" in rule.methods
        ):
            rule.methods.discard("OPTIONS")
    flask_app.url_map.update()
