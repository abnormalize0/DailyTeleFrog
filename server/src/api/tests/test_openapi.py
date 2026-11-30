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

    articles_get_params = {
        param["name"]: param for param in paths["/articles"]["get"]["parameters"]
    }
    assert articles_get_params["sort_column"]["schema"]["default"] == "creation_date"
    assert articles_get_params["sort_column"]["schema"]["enum"] == [
        "creation_date",
        "rating",
    ]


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
            "body": {"blocks": []},
            "preview": {"text": "ok"},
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
        "/articles?indexes=0&indexes=1&include_nonsub=false&include_nonsub=true",
        method="GET",
    ):
        query_model, query_err = validation.parse_query(schemas.ArticlesGetQuery)
        assert query_model is None
        assert query_err is not None
        assert query_err.status_code == 422
        details = {
            item["pointer"]: item["detail"] for item in query_err.get_json()["errors"]
        }
        assert details["/include_nonsub"] == "must not be repeated"
