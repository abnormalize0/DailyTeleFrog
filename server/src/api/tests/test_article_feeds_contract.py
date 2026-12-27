"""
Контрактные unit-тесты разделённых лент статей (`GET /articles/popular`,
`GET /articles/new`, `GET /articles/personal`) и удаления `GET /articles`:
проверяют OpenAPI-схемы, HTTP-валидацию query-параметров и статус `405`
для удалённого `GET /articles` (`REQ-ART-005`, `REQ-ART-007`, `REQ-ART-010`,
`REQ-ART-011`, `REQ-ART-012`, `REQ-ART-013`).
"""

from __future__ import annotations

from src.api import api, openapi, shared

_ = api


def _query_param_schemas(
    spec: dict[str, object], path: str, method: str = "get"
) -> dict[str, dict[str, object]]:
    """Возвращает словарь `{имя: schema}` query-параметров операции OpenAPI."""
    paths = spec["paths"]
    assert isinstance(paths, dict)
    path_item = paths[path]
    assert isinstance(path_item, dict)
    operation = path_item[method]
    assert isinstance(operation, dict)
    params = operation["parameters"]
    assert isinstance(params, list)
    result: dict[str, dict[str, object]] = {}
    for param in params:
        assert isinstance(param, dict)
        if param.get("in") == "query":
            schema = param["schema"]
            assert isinstance(schema, dict)
            result[str(param["name"])] = schema
    return result


def test_split_article_feeds_openapi_and_http_validation_contract() -> None:
    """AC-01..AC-04 / REQ-ART-010..013: три ленты активны, GET /articles -> 405."""
    spec = openapi.build_openapi_spec()
    paths = spec["paths"]
    assert isinstance(paths, dict)

    # POST /articles сохранён, а GET /articles полностью удалён.
    assert "post" in paths["/articles"]
    assert "get" not in paths["/articles"]

    for feed_path in ("/articles/popular", "/articles/new", "/articles/personal"):
        assert feed_path in paths
        assert "get" in paths[feed_path]

    popular_params = _query_param_schemas(spec, "/articles/popular")
    assert popular_params["period"]["enum"] == ["day", "week", "month", "year", "all"]
    assert popular_params["period"]["default"] == "week"
    assert "lower_date" not in popular_params
    assert "upper_date" not in popular_params
    for removed in ("sort_column", "sort_direction", "include_nonsub"):
        assert removed not in popular_params

    for chrono_path in ("/articles/new", "/articles/personal"):
        chrono_params = _query_param_schemas(spec, chrono_path)
        assert "lower_date" in chrono_params
        assert "upper_date" in chrono_params
        assert "period" not in chrono_params
        for removed in ("sort_column", "sort_direction", "include_nonsub"):
            assert removed not in chrono_params

    # Проверка HTTP-ответов маршрутизации и валидации на уровне Flask test_client.
    client = shared.app.test_client()

    # Удалённый GET /articles -> 405 Method Not Allowed (Allow без GET, с POST).
    removed_resp = client.get("/articles")
    assert removed_resp.status_code == 405
    assert removed_resp.content_type == "application/problem+json"
    allow_header = removed_resp.headers.get("Allow", "")
    assert "POST" in allow_header
    assert "GET" not in allow_header

    # Валидация параметров на /articles/popular до обращения к БД.
    for query_str, pointer, detail in (
        (
            "period=decade",
            "/period",
            "must be one of ['day', 'week', 'month', 'year', 'all']",
        ),
        ("period=day&period=week", "/period", "must not be repeated"),
        ("lower_date=1000", "/lower_date", "unknown field"),
        ("upper_date=2000", "/upper_date", "unknown field"),
        ("sort_column=rating", "/sort_column", "unknown field"),
        ("sort_direction=ascending", "/sort_direction", "unknown field"),
        ("include_nonsub=false", "/include_nonsub", "unknown field"),
    ):
        resp = client.get(f"/articles/popular?{query_str}")
        assert resp.status_code == 422, (query_str, resp.get_data(as_text=True))
        body = resp.get_json()
        assert body["type"] == "/errors/validation"
        assert body["errors"] == [{"pointer": pointer, "detail": detail}]

    # Валидация параметров на /articles/new и /articles/personal до обращения к БД.
    for chrono_path in ("/articles/new", "/articles/personal"):
        for query_str, pointer, detail in (
            ("period=day", "/period", "unknown field"),
            ("sort_column=creation_date", "/sort_column", "unknown field"),
            ("sort_direction=ascending", "/sort_direction", "unknown field"),
            ("include_nonsub=false", "/include_nonsub", "unknown field"),
            (
                "lower_date=2000&upper_date=1000",
                "/lower_date",
                "must be less than or equal to upper_date",
            ),
            (
                "lower_rating=5&upper_rating=1",
                "/lower_rating",
                "must be less than or equal to upper_rating",
            ),
        ):
            resp = client.get(f"{chrono_path}?{query_str}")
            assert resp.status_code == 422, (
                chrono_path,
                query_str,
                resp.get_data(as_text=True),
            )
            body = resp.get_json()
            assert body["type"] == "/errors/validation"
            assert body["errors"] == [{"pointer": pointer, "detail": detail}]
