import importlib
import json
from pathlib import Path

from src.api import shared

importlib.import_module("src.api.api")

SERVER_ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = SERVER_ROOT / "openapi.json"


def _collect_refs(node: object) -> list[str]:
    refs: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                refs.append(value)
            else:
                refs.extend(_collect_refs(value))
    elif isinstance(node, list):
        for item in node:
            refs.extend(_collect_refs(item))
    return refs


def _resolve_json_pointer(doc: dict[str, object], pointer: str) -> object:
    assert pointer.startswith("#/"), f"Неподдерживаемый $ref: {pointer}"
    current: object = doc
    for raw_part in pointer[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        assert isinstance(current, dict), f"Узел не dict для {pointer}"
        assert part in current, f"Отсутствует сегмент {part!r} в $ref {pointer}"
        current = current[part]
    return current


def test_openapi_spec_matches_committed_file() -> None:
    from src.api import openapi

    assert OPENAPI_PATH.is_file(), f"Не найден файл спецификации: {OPENAPI_PATH}"
    expected = openapi.render_openapi_json()
    actual = OPENAPI_PATH.read_text(encoding="utf-8")
    assert actual == expected


def test_openapi_serialization_is_deterministic() -> None:
    from src.api import openapi

    first = openapi.render_openapi_json()
    second = openapi.render_openapi_json()
    assert first == second

    parsed = json.loads(first)
    reserialized = (
        json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )
    assert first == reserialized


def test_openapi_all_refs_are_valid() -> None:
    from src.api import openapi

    spec = openapi.build_openapi_spec()
    refs = _collect_refs(spec)
    assert refs, "В OpenAPI-спецификации должны быть $ref ссылки на компоненты"
    for ref in refs:
        _resolve_json_pointer(spec, ref)


def test_openapi_documents_rfc9457_errors() -> None:
    from src.api import openapi

    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    schemas = components["schemas"]
    assert isinstance(schemas, dict)
    assert "ProblemDetails" in schemas
    assert "ValidationProblemDetails" in schemas

    paths = spec["paths"]
    assert isinstance(paths, dict)
    assert "/openapi.json" in paths
    assert "/articles" in paths
    for path_item in paths.values():
        assert isinstance(path_item, dict)
        for operation in path_item.values():
            assert isinstance(operation, dict)
            responses = operation["responses"]
            assert isinstance(responses, dict)
            assert "422" in responses
            assert "application/problem+json" in responses["422"]["content"]
            if "requestBody" in operation:
                assert "400" in responses
                assert "application/problem+json" in responses["400"]["content"]

    openapi_get_resp = paths["/openapi.json"]["get"]["responses"]["200"]
    assert "application/json" in openapi_get_resp["content"]

    patch_props = schemas["UsersMePatchRequest"]["properties"]
    for prop in patch_props.values():
        assert "anyOf" not in prop
        assert prop.get("default") is not None or "default" not in prop

    articles_popular_params = {
        param["name"]: param
        for param in paths["/articles/popular"]["get"]["parameters"]
    }
    assert articles_popular_params["period"]["schema"]["default"] == "week"
    assert articles_popular_params["period"]["schema"]["enum"] == [
        "day",
        "week",
        "month",
        "year",
        "all",
    ]
    assert "get" not in paths["/articles"]
    assert "/articles/new" in paths
    assert "/articles/personal" in paths


def test_response_models_preserve_nullable_fields() -> None:
    from src.api import schemas

    author_data = {
        "avatar": None,
        "nickname": "Tester",
        "description": None,
        "username": "tester",
        "is_deleted": False,
    }
    author = schemas.AuthorPreview.model_validate(author_data)
    dumped_author = author.model_dump(mode="json", exclude_unset=True)
    assert dumped_author == author_data

    user_me = schemas.UserMeDataResponse.model_validate(
        {"avatar": None, "description": None}
    )
    assert user_me.model_dump(mode="json", exclude_unset=True) == {
        "avatar": None,
        "description": None,
    }


def test_strict_json_vs_query_parsing_and_error_mapping() -> None:
    from src.api import schemas, validation

    with shared.app.test_request_context(
        "/articles",
        method="POST",
        json={
            "title": "   ",
            "body": [{"type": "text", "content": "ok"}],
            "preview_text": "ok",
            "tags": ["good", "bad\x00tag"],
            "extra_field": 1,
        },
    ):
        model, err = validation.parse_body(schemas.ArticlesPostRequest)
        assert model is None
        assert err is not None
        assert err.status_code == 422
        payload = err.get_json()
        assert payload["type"] == "/errors/validation"
        details = {item["pointer"]: item["detail"] for item in payload["errors"]}
        assert details["/title"] == "must not be blank"
        assert details["/tags"] == "must be valid Unicode text"
        assert details["/extra_field"] == "unknown field"

    with shared.app.test_request_context(
        "/articles/1/comments",
        method="POST",
        json={"text": "hello", "parent": "123"},
    ):
        comment_model, comment_err = validation.parse_body(
            schemas.ArticlesCommentsPostRequest
        )
        assert comment_model is None
        assert comment_err is not None
        assert comment_err.status_code == 422
        details = {
            item["pointer"]: item["detail"] for item in comment_err.get_json()["errors"]
        }
        assert details["/parent"] == "must be int"

    with shared.app.test_request_context(
        "/articles/1/comments",
        method="POST",
        json={"text": "hello", "parent": True},
    ):
        bool_model, bool_err = validation.parse_body(
            schemas.ArticlesCommentsPostRequest
        )
        assert bool_model is None
        assert bool_err is not None
        assert bool_err.status_code == 422
        details = {
            item["pointer"]: item["detail"] for item in bool_err.get_json()["errors"]
        }
        assert details["/parent"] == "must be int"

    with shared.app.test_request_context(
        "/users/me",
        method="PATCH",
        json={"nickname": None},
    ):
        null_model, null_err = validation.parse_body(schemas.UsersMePatchRequest)
        assert null_model is None
        assert null_err is not None
        assert null_err.status_code == 422
        details = {
            item["pointer"]: item["detail"] for item in null_err.get_json()["errors"]
        }
        assert details["/nickname"] == "must be str"

    with shared.app.test_request_context(
        "/articles/popular?limit=10&period=day&period=week",
        method="GET",
    ):
        query_model, query_err = validation.parse_query(schemas.ArticlesPopularGetQuery)
        assert query_model is None
        assert query_err is not None
        assert query_err.status_code == 422
        details = {
            item["pointer"]: item["detail"] for item in query_err.get_json()["errors"]
        }
        assert details["/period"] == "must not be repeated"


def _find_missing_schema_refs(source_text: str) -> list[str]:
    import ast
    import re

    from src.api import schemas

    public_exports = set(schemas.__all__)
    tree = ast.parse(source_text)
    schema_ref_re = re.compile(r"\bschemas\.([A-Za-z_][A-Za-z0-9_]*)\b")
    missing: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        doc = ast.get_docstring(node)
        if not doc:
            continue
        for name in schema_ref_re.findall(doc):
            if name not in public_exports:
                missing.append(name)
    return list(dict.fromkeys(missing))


def test_route_docstring_schema_refs_exist() -> None:
    import ast
    import re

    routes_dir = SERVER_ROOT / "src" / "api" / "routes"
    route_files = sorted(
        path for path in routes_dir.glob("*.py") if path.name != "__init__.py"
    )
    assert route_files, "Не найдены файлы роутов в src/api/routes/"

    schema_ref_re = re.compile(r"\bschemas\.([A-Za-z_][A-Za-z0-9_]*)\b")
    total_refs = 0
    for route_path in route_files:
        source_text = route_path.read_text(encoding="utf-8")
        missing = _find_missing_schema_refs(source_text)
        assert not missing, (
            f"В докстрингах {route_path.name} указаны несуществующие схемы: "
            f"{', '.join(missing)}"
        )
        tree = ast.parse(source_text)
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                doc = ast.get_docstring(node)
                if doc:
                    total_refs += len(schema_ref_re.findall(doc))

    assert total_refs > 0, "В докстрингах роутов должны быть ссылки schemas.<Name>"
    assert _find_missing_schema_refs(
        'def f() -> None:\n    """См. schemas.NonExistentSchema и schemas.users."""\n'
    ) == ["NonExistentSchema", "users"]


def _is_openapi_nullable(prop: dict[str, object]) -> bool:
    if prop.get("type") == "null":
        return True
    any_of = prop.get("anyOf")
    if isinstance(any_of, list):
        return any(
            isinstance(item, dict) and item.get("type") == "null" for item in any_of
        )
    return False


def _is_annotation_nullable(annotation: object) -> bool:
    from typing import get_args

    return type(None) in get_args(annotation)


def test_user_response_schemas_match_db_nullable() -> None:
    from src.api import openapi, schemas
    from src.db import scheme

    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    author_oa = oa_schemas["AuthorPreview"]
    assert isinstance(author_oa, dict)
    author_props = author_oa["properties"]
    assert isinstance(author_props, dict)

    user_me_oa = oa_schemas["UserMeDataResponse"]
    assert isinstance(user_me_oa, dict)
    user_me_props = user_me_oa["properties"]
    assert isinstance(user_me_props, dict)

    user_cols = scheme.User.__table__.columns
    for col_name in ("avatar", "nickname", "description", "username", "is_deleted"):
        expected_nullable = bool(user_cols[col_name].nullable)
        field_info = schemas.AuthorPreview.model_fields[col_name]
        assert _is_annotation_nullable(field_info.annotation) is expected_nullable
        prop = author_props[col_name]
        assert isinstance(prop, dict)
        assert _is_openapi_nullable(prop) is expected_nullable

    for col_name in ("nickname", "email", "avatar", "description", "creation_date"):
        expected_nullable = bool(user_cols[col_name].nullable)
        prop = user_me_props[col_name]
        assert isinstance(prop, dict)
        assert _is_openapi_nullable(prop) is expected_nullable

    comment_cols = scheme.Comment.__table__.columns
    comment_node_oa = oa_schemas["CommentTreeNodeResponse"]
    assert isinstance(comment_node_oa, dict)
    comment_node_props = comment_node_oa["properties"]
    assert isinstance(comment_node_props, dict)
    for schema_field, db_col in (("text", "text"),):
        expected_nullable = bool(comment_cols[db_col].nullable)
        prop = comment_node_props[schema_field]
        assert isinstance(prop, dict)
        assert _is_openapi_nullable(prop) is expected_nullable
    author_preview_prop = comment_node_props["author_preview"]
    assert isinstance(author_preview_prop, dict)
    assert _is_openapi_nullable(author_preview_prop) is False

    # Проверяем все ApiResponseModel в components/schemas (включая $defs):
    # поля с default=None без nullable_response=True не должны иметь null в OpenAPI.
    for export_name in schemas.__all__:
        obj = getattr(schemas, export_name)
        if not (
            isinstance(obj, type)
            and issubclass(obj, schemas.ApiResponseModel)
            and obj is not schemas.ApiResponseModel
        ):
            continue
        if export_name not in oa_schemas:
            continue
        oa_model = oa_schemas[export_name]
        assert isinstance(oa_model, dict)
        oa_props = oa_model.get("properties")
        if not isinstance(oa_props, dict):
            continue
        for field_name, field_info in obj.model_fields.items():
            extra = field_info.json_schema_extra
            is_nullable_resp = (
                isinstance(extra, dict) and extra.get("nullable_response") is True
            )
            if (
                field_info.default is None
                and field_info.default_factory is None
                and not is_nullable_resp
                and not field_info.is_required()
            ):
                prop_key = field_info.alias or field_name
                prop = oa_props[prop_key]
                assert isinstance(prop, dict)
                assert not _is_openapi_nullable(prop), (
                    f"{export_name}.{prop_key} не должен быть nullable без "
                    "nullable_response=True"
                )
                assert not (
                    "default" in prop and prop["default"] is None
                ), f"{export_name}.{prop_key} не должен содержать default: null"

    assert _is_openapi_nullable({"type": "string"}) is False
    normalized_plain = openapi._normalize_response_property(
        {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}
    )
    assert _is_openapi_nullable(normalized_plain) is False
    normalized_nullable = openapi._normalize_response_property(
        {
            "anyOf": [{"type": "string"}, {"type": "null"}],
            "default": None,
            "nullable_response": True,
        }
    )
    assert _is_openapi_nullable(normalized_nullable) is True
    assert "nullable_response" not in normalized_nullable


def _find_exclude_none_calls(source_text: str) -> list[int]:
    import ast

    tree = ast.parse(source_text)
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in ("model_dump", "model_dump_json")
        ):
            continue
        for kw in node.keywords:
            if (
                kw.arg == "exclude_none"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value is True
            ):
                lines.append(node.lineno)
    return lines


def test_routes_do_not_use_exclude_none() -> None:
    api_dir = SERVER_ROOT / "src" / "api"
    for py_path in sorted(api_dir.rglob("*.py")):
        if "tests" in py_path.parts:
            continue
        bad_lines = _find_exclude_none_calls(py_path.read_text(encoding="utf-8"))
        assert not bad_lines, (
            f"Запрещён model_dump/model_dump_json(..., exclude_none=True) в "
            f"{py_path.relative_to(SERVER_ROOT)}:{bad_lines}"
        )

    assert _find_exclude_none_calls(
        "res.model_dump(mode='json', exclude_none=True)"
    ) == [1]
    assert _find_exclude_none_calls("res.model_dump_json(exclude_none=True)") == [1]


def test_openapi_error_titles_are_sorted_deterministically() -> None:
    from src.api import openapi
    from src.api.registry import RouteContract
    from src.request_status import ErrorType

    expected_title = "Invalid credentials, Missing or invalid token"
    assert (
        openapi._format_error_titles(
            [ErrorType.InvalidToken, ErrorType.InvalidCredentials]
        )
        == expected_title
    )
    assert (
        openapi._format_error_titles(
            [ErrorType.InvalidCredentials, ErrorType.InvalidToken]
        )
        == expected_title
    )

    first_contract = RouteContract(
        path="/demo",
        method="POST",
        operation_id="demo_first",
        summary="Demo",
        tag="Demo",
        auth="required",
        error_types=(ErrorType.InvalidToken, ErrorType.InvalidCredentials),
    )
    second_contract = RouteContract(
        path="/demo",
        method="POST",
        operation_id="demo_second",
        summary="Demo",
        tag="Demo",
        auth="required",
        error_types=(ErrorType.InvalidCredentials, ErrorType.InvalidToken),
    )

    first_responses = openapi._build_error_responses(first_contract)
    second_responses = openapi._build_error_responses(second_contract)
    assert first_responses == second_responses
    assert first_responses["401"]["description"] == expected_title


def test_rewrite_defs_refs_normalizes_nested_defs() -> None:
    from src.api import openapi

    raw_response_schema: dict[str, object] = {
        "type": "object",
        "properties": {"node": {"$ref": "#/$defs/OuterNode"}},
        "$defs": {
            "OuterNode": {
                "type": "object",
                "properties": {
                    "child": {"$ref": "#/$defs/InnerNode"},
                    "note": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                    },
                    "avatar": {
                        "anyOf": [{"type": "string"}, {"type": "null"}],
                        "default": None,
                        "nullable_response": True,
                    },
                },
                "$defs": {
                    "InnerNode": {
                        "type": "object",
                        "properties": {
                            "label": {
                                "anyOf": [{"type": "string"}, {"type": "null"}],
                                "default": None,
                            }
                        },
                    }
                },
            }
        },
    }
    resp_components: dict[str, object] = {}
    rewritten = openapi._rewrite_defs_refs(
        raw_response_schema, resp_components, is_input=False
    )
    assert isinstance(rewritten, dict)
    assert rewritten["properties"] == {
        "node": {"$ref": "#/components/schemas/OuterNode"}
    }
    outer = resp_components["OuterNode"]
    assert isinstance(outer, dict)
    outer_props = outer["properties"]
    assert isinstance(outer_props, dict)
    assert outer_props["child"] == {"$ref": "#/components/schemas/InnerNode"}
    assert outer_props["note"] == {"type": "string"}
    assert _is_openapi_nullable(outer_props["avatar"]) is True
    assert "nullable_response" not in outer_props["avatar"]
    assert "default" not in outer_props["avatar"]

    inner = resp_components["InnerNode"]
    assert isinstance(inner, dict)
    assert inner["properties"] == {"label": {"type": "string"}}

    raw_input_schema: dict[str, object] = {
        "type": "object",
        "properties": {"item": {"$ref": "#/$defs/FilterDef"}},
        "$defs": {
            "FilterDef": {
                "type": "object",
                "properties": {
                    "sort": {
                        "anyOf": [
                            {"type": "string", "enum": ["asc", "desc"]},
                            {"type": "null"},
                        ],
                        "default": None,
                    }
                },
            }
        },
    }
    input_components: dict[str, object] = {}
    openapi._rewrite_defs_refs(raw_input_schema, input_components, is_input=True)
    filter_def = input_components["FilterDef"]
    assert isinstance(filter_def, dict)
    assert filter_def["properties"] == {
        "sort": {
            "type": "string",
            "enum": ["asc", "desc"],
        }
    }


def test_all_api_response_models_are_exported_and_normalized() -> None:
    from src.api import openapi, schemas

    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    def _collect_subclasses(
        base: type[schemas.ApiResponseModel],
    ) -> list[type[schemas.ApiResponseModel]]:
        found: list[type[schemas.ApiResponseModel]] = []
        for sub in base.__subclasses__():
            found.append(sub)
            found.extend(_collect_subclasses(sub))
        return found

    all_models = _collect_subclasses(schemas.ApiResponseModel)
    assert all_models, "Должны быть зарегистрированы подклассы ApiResponseModel"
    exports = set(schemas.__all__)
    for model_cls in all_models:
        assert (
            model_cls.__name__ in exports
        ), f"{model_cls.__name__} отсутствует в schemas.__all__"
        assert (
            model_cls.__name__ in oa_schemas
        ), f"{model_cls.__name__} отсутствует в components/schemas"
        oa_model = oa_schemas[model_cls.__name__]
        assert isinstance(oa_model, dict)
        assert isinstance(
            oa_model.get("properties"), dict
        ), f"{model_cls.__name__} не содержит properties в components/schemas"


def test_openapi_url_map_matches_registry() -> None:
    from src.api import registry

    contracts = registry.get_contracts()
    registry_keys = {(contract.path, contract.method.lower()) for contract in contracts}
    assert len(registry_keys) == len(
        contracts
    ), "В registry.get_contracts() обнаружены дубликаты (path, method)"

    flask_keys: set[tuple[str, str]] = set()
    for rule in shared.app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        methods = rule.methods or set()
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            flask_keys.add((rule.rule, method.lower()))

    assert flask_keys == registry_keys, (
        f"Расхождение Flask url_map и registry.get_contracts(): "
        f"только в Flask={sorted(flask_keys - registry_keys)}, "
        f"только в registry={sorted(registry_keys - flask_keys)}"
    )


def test_register_contract_rejects_duplicate_operation_id() -> None:
    import pytest

    from src.api import registry

    contracts = registry.get_contracts()
    operation_ids = [contract.operation_id for contract in contracts]
    assert len(operation_ids) == len(
        set(operation_ids)
    ), "В registry.get_contracts() обнаружены дубликаты operation_id"

    # Негативный тест: регистрация нового маршрута с уже занятым operation_id
    # должна падать с ValueError и не менять состояние реестра.
    existing_op_id = contracts[0].operation_id
    duplicate = registry.RouteContract(
        path="/__duplicate_op_id_probe__",
        method="GET",
        operation_id=existing_op_id,
        summary="Probe",
        tag="Probe",
    )
    saved_contracts = list(registry._CONTRACTS)
    saved_keys = set(registry._CONTRACT_KEYS)
    saved_op_ids = set(registry._OPERATION_IDS)
    try:
        with pytest.raises(ValueError, match="Duplicate operation_id"):
            registry.register_contract(duplicate)
    finally:
        registry._CONTRACTS[:] = saved_contracts
        registry._CONTRACT_KEYS.clear()
        registry._CONTRACT_KEYS.update(saved_keys)
        registry._OPERATION_IDS.clear()
        registry._OPERATION_IDS.update(saved_op_ids)


def test_openapi_has_no_unused_component_schemas() -> None:
    from src.api import openapi

    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    prefix = "#/components/schemas/"
    reachable: set[str] = set()
    queue = [
        ref[len(prefix) :]
        for ref in _collect_refs(spec["paths"])
        if ref.startswith(prefix)
    ]
    while queue:
        schema_name = queue.pop()
        if schema_name in reachable:
            continue
        reachable.add(schema_name)
        schema_body = oa_schemas.get(schema_name)
        if schema_body is not None:
            for ref in _collect_refs(schema_body):
                if ref.startswith(prefix):
                    target = ref[len(prefix) :]
                    if target not in reachable:
                        queue.append(target)

    unused = sorted(set(oa_schemas.keys()) - reachable)
    assert not unused, f"Найдены неиспользуемые схемы в components/schemas: {unused}"


def test_all_response_schemas_match_db_nullable() -> None:
    from src.api import openapi
    from src.db import scheme

    spec = openapi.build_openapi_spec()
    components = spec["components"]
    assert isinstance(components, dict)
    oa_schemas = components["schemas"]
    assert isinstance(oa_schemas, dict)

    user_cols = scheme.User.__table__.columns
    article_cols = scheme.Article.__table__.columns
    comment_cols = scheme.Comment.__table__.columns

    # Соответствие полей response-моделей колонкам БД.
    # Comment.parent_id в БД nullable (NULL для корневых), но API намеренно
    # отдаёт -1 (non-nullable int), поэтому это поле проверяется отдельно.
    checks = [
        (
            "DeletedAuthorPreview",
            user_cols,
            [("is_deleted", "is_deleted")],
        ),
        (
            "UserCreateResponse",
            user_cols,
            [("username", "username")],
        ),
        (
            "ArticleCreateResponse",
            article_cols,
            [("article_id", "id")],
        ),
        (
            "ArticlePreviewResponse",
            article_cols,
            [
                ("id", "id"),
                ("title", "title"),
                ("creation_date", "creation_date"),
                ("article_preview", "article_preview"),
            ],
        ),
        (
            "ArticleFullPayload",
            article_cols,
            [
                ("creation_date", "creation_date"),
                ("title", "title"),
                ("body", "body"),
                ("article_preview", "article_preview"),
            ],
        ),
        (
            "ArticleDataResponse",
            article_cols,
            [("creation_date", "creation_date")],
        ),
        (
            "CommentCreateResponse",
            comment_cols,
            [("id", "id")],
        ),
        (
            "CommentTreeNodeResponse",
            comment_cols,
            [
                ("id", "id"),
                ("is_deleted", "is_deleted"),
                ("text", "text"),
                ("creation_date", "creation_date"),
            ],
        ),
        (
            "CommentItemResponse",
            comment_cols,
            [
                ("id", "id"),
                ("article_id", "article_id"),
                ("is_deleted", "is_deleted"),
                ("text", "text"),
                ("creation_date", "creation_date"),
            ],
        ),
        (
            "CommentDataResponse",
            comment_cols,
            [("is_deleted", "is_deleted"), ("creation_date", "creation_date")],
        ),
    ]

    for schema_name, db_cols, field_pairs in checks:
        oa_model = oa_schemas[schema_name]
        assert isinstance(oa_model, dict)
        oa_props = oa_model["properties"]
        assert isinstance(oa_props, dict)
        for schema_field, db_col in field_pairs:
            expected_nullable = bool(db_cols[db_col].nullable)
            prop = oa_props[schema_field]
            assert isinstance(prop, dict)
            assert _is_openapi_nullable(prop) is expected_nullable, (
                f"{schema_name}.{schema_field} (БД {db_col}): "
                f"ожидалось nullable={expected_nullable}"
            )


_JSON_SCHEMA_METADATA_KEYS = frozenset({"title", "description", "default"})
_JSON_SCHEMA_SUPPORTED_KEYS = frozenset(
    {
        "$ref",
        "type",
        "minLength",
        "maxLength",
        "required",
        "properties",
        "additionalProperties",
        "oneOf",
        "anyOf",
        "allOf",
        "not",
    }
)


def _matches_json_type(json_type: str, value: object) -> bool:
    """Проверяет соответствие Python-значения типу JSON Schema 2020-12."""
    if json_type == "object":
        return isinstance(value, dict)
    if json_type == "string":
        return isinstance(value, str)
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "boolean":
        return isinstance(value, bool)
    if json_type == "null":
        return value is None
    raise AssertionError(f"Неподдерживаемый JSON Schema type: {json_type!r}")


def _matches_object_schema(
    spec: dict[str, object], schema: dict[str, object], value: dict[object, object]
) -> bool:
    """Проверяет `required`, `properties` и `additionalProperties` для JSON-объекта."""
    required = schema.get("required")
    if isinstance(required, list) and any(key not in value for key in required):
        return False
    props = schema.get("properties")
    if isinstance(props, dict):
        for prop_name, prop_schema in props.items():
            if prop_name in value:
                assert isinstance(prop_schema, dict)
                if not _matches_json_schema(spec, prop_schema, value[prop_name]):
                    return False
    if schema.get("additionalProperties") is False:
        allowed_keys = set(props.keys()) if isinstance(props, dict) else set()
        if any(key not in allowed_keys for key in value):
            return False
    return True


def _matches_combinators(
    spec: dict[str, object], schema: dict[str, object], value: object
) -> bool:
    """Проверяет комбинаторы `oneOf`, `anyOf`, `allOf` и `not`."""
    one_of = schema.get("oneOf")
    if isinstance(one_of, list):
        matches = sum(
            1
            for sub in one_of
            if isinstance(sub, dict) and _matches_json_schema(spec, sub, value)
        )
        if matches != 1:
            return False

    any_of = schema.get("anyOf")
    if isinstance(any_of, list) and not any(
        isinstance(sub, dict) and _matches_json_schema(spec, sub, value)
        for sub in any_of
    ):
        return False

    all_of = schema.get("allOf")
    if isinstance(all_of, list) and not all(
        isinstance(sub, dict) and _matches_json_schema(spec, sub, value)
        for sub in all_of
    ):
        return False

    not_schema = schema.get("not")
    return not (
        isinstance(not_schema, dict) and _matches_json_schema(spec, not_schema, value)
    )


def _matches_json_schema(
    spec: dict[str, object], schema: dict[str, object], value: object
) -> bool:
    """Проверяет JSON-значение по подмножеству JSON Schema 2020-12 для OpenAPI 3.1."""
    unknown_keys = (
        set(schema.keys()) - _JSON_SCHEMA_SUPPORTED_KEYS - _JSON_SCHEMA_METADATA_KEYS
    )
    assert not unknown_keys, f"Неподдерживаемые ключи JSON Schema: {unknown_keys}"

    ref = schema.get("$ref")
    if isinstance(ref, str):
        resolved = _resolve_json_pointer(spec, ref)
        assert isinstance(resolved, dict)
        if not _matches_json_schema(spec, resolved, value):
            return False

    json_type = schema.get("type")
    if isinstance(json_type, str) and not _matches_json_type(json_type, value):
        return False

    if isinstance(value, str):
        min_len = schema.get("minLength")
        if isinstance(min_len, int) and len(value) < min_len:
            return False
        max_len = schema.get("maxLength")
        if isinstance(max_len, int) and len(value) > max_len:
            return False

    if isinstance(value, dict) and not _matches_object_schema(spec, schema, value):
        return False

    return _matches_combinators(spec, schema, value)


def test_auth_login_openapi_schema_matches_validator() -> None:
    """Схема `POST /auth/login` в OpenAPI совпадает с `AuthLoginPostRequest`."""
    from src.api import openapi, schemas, validation
    from src.api.schemas.base import AUTH_FIELD_MAX_LENGTH

    spec = openapi.build_openapi_spec()
    client = shared.app.test_client()
    http_resp = client.get("/openapi.json")
    assert http_resp.status_code == 200
    assert http_resp.get_json() == spec

    paths = spec["paths"]
    assert isinstance(paths, dict)
    login_op = paths["/auth/login"]["post"]
    assert isinstance(login_op, dict)
    login_schema = login_op["requestBody"]["content"]["application/json"]["schema"]
    assert isinstance(login_schema, dict)

    resolved_login = _resolve_json_pointer(spec, str(login_schema["$ref"]))
    assert isinstance(resolved_login, dict)

    cases: list[tuple[dict[str, object], bool]] = [
        ({"username": "frog", "password": "secret"}, True),
        ({"email": "frog@test.test", "password": "secret"}, True),
        ({"username": " ", "password": "secret"}, True),
        ({"email": " ", "password": "secret"}, True),
        ({"username": "frog", "password": ""}, True),
        (
            {
                "username": "u" * AUTH_FIELD_MAX_LENGTH,
                "password": "p" * AUTH_FIELD_MAX_LENGTH,
            },
            True,
        ),
        (
            {
                "email": "e" * AUTH_FIELD_MAX_LENGTH,
                "password": "p" * AUTH_FIELD_MAX_LENGTH,
            },
            True,
        ),
        ({"password": "secret"}, False),
        ({"username": "", "password": "secret"}, False),
        ({"email": "", "password": "secret"}, False),
        ({"username": "frog", "email": "frog@test.test", "password": "secret"}, False),
        ({"username": "frog", "email": "", "password": "secret"}, False),
        ({"username": "", "email": "frog@test.test", "password": "secret"}, False),
        ({"username": "", "email": "", "password": "secret"}, False),
        ({"username": "frog"}, False),
        ({"email": "frog@test.test"}, False),
        ({}, False),
        ({"username": "frog", "password": "secret", "extra": "x"}, False),
        ({"username": None, "password": "secret"}, False),
        ({"email": None, "password": "secret"}, False),
        ({"username": 123, "password": "secret"}, False),
        ({"username": "u" * (AUTH_FIELD_MAX_LENGTH + 1), "password": "secret"}, False),
        ({"email": "e" * (AUTH_FIELD_MAX_LENGTH + 1), "password": "secret"}, False),
        ({"username": "frog", "password": "p" * (AUTH_FIELD_MAX_LENGTH + 1)}, False),
    ]

    for payload, expected_valid in cases:
        schema_ok = _matches_json_schema(spec, login_schema, payload)
        parsed, errors = validation.validate_model(
            schemas.AuthLoginPostRequest, payload
        )
        model_ok = parsed is not None and not errors
        assert (
            model_ok is expected_valid
        ), f"AuthLoginPostRequest разошёлся с ожиданием для {payload!r}: {errors}"
        assert (
            schema_ok is expected_valid
        ), f"OpenAPI-схема разошлась с ожиданием для {payload!r}: schema_ok={schema_ok}"
        assert (
            schema_ok is model_ok
        ), f"OpenAPI-схема и валидатор разошлись для {payload!r}"

    props = resolved_login["properties"]
    assert isinstance(props, dict)
    assert "default" not in props["username"]
    assert "default" not in props["email"]


def test_openapi_documents_413_for_operations_with_request_body() -> None:
    """Проверяет, что каждая операция с requestBody документирует 413 ProblemDetails."""
    from src.api import openapi

    spec = openapi.build_openapi_spec()
    paths = spec["paths"]
    assert isinstance(paths, dict)

    checked_with_body = 0
    for path_item in paths.values():
        assert isinstance(path_item, dict)
        for operation in path_item.values():
            assert isinstance(operation, dict)
            responses = operation["responses"]
            assert isinstance(responses, dict)
            if "requestBody" in operation:
                assert "413" in responses
                resp_413 = responses["413"]
                assert isinstance(resp_413, dict)
                content = resp_413["content"]
                assert isinstance(content, dict)
                assert content["application/problem+json"]["schema"] == {
                    "$ref": "#/components/schemas/ProblemDetails"
                }
                checked_with_body += 1

    assert checked_with_body > 0
