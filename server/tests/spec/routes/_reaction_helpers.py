"""
Общие e2e-хелперы для зеркальных тестов реакций (`like`/`dislike`) статей и
комментариев (`REQ-ART-009`, `REQ-CMT-006`, `REQ-USR-009`, `decisions/0026`).
"""

from typing import Literal

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
)

ResourceKind = Literal["article", "comment"]
ReactionKind = Literal["like", "dislike"]


def _base_path(resource: ResourceKind, entity_id: int) -> str:
    return (
        f"/articles/{entity_id}" if resource == "article" else f"/comments/{entity_id}"
    )


def assert_reaction_put_contract(
    *,
    resource: ResourceKind,
    reaction: ReactionKind,
    entity_id: int,
    other_entity_id: int | None,
    author_token: str,
    reader_token: str,
) -> None:
    """Проверяет PUT /<resource>/{id}/<reaction>: авторизация, запрет на свой
    контент, 404, идемпотентность, переключение противоположной реакции и рейтинг.
    """
    opposite: ReactionKind = "dislike" if reaction == "like" else "like"
    counter_field = f"{reaction}s"
    opposite_field = f"{opposite}s"
    expected_rating = 1 if reaction == "like" else -1
    base = _base_path(resource, entity_id)
    endpoint = f"{base}/{reaction}"
    missing_endpoint = f"{_base_path(resource, entity_id + 1000)}/{reaction}"
    data_endpoint = f"{base}/data"

    check_endpoint_structure(endpoint, "put")
    assert_preflight_allows(endpoint, "PUT")
    assert_preflight_allows(endpoint, "DELETE")

    # Без токена -> 401; на свой объект -> 403; на несуществующий -> 404.
    assert_error(
        requests.put(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )
    assert_error(
        requests.put(
            LOCALHOST + endpoint,
            headers=auth_headers(author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "forbidden",
        f"User cannot like or dislike their own {resource}",
    )
    assert_error(
        requests.put(
            LOCALHOST + missing_endpoint,
            headers=auth_headers(reader_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "not-found",
        f"Cannot find {resource} with id: {entity_id + 1000}",
    )

    # Применение реакции, влияние на рейтинг автора и идемпотентность повторного PUT.
    reader_headers = auth_headers(reader_token)
    assert_ok(
        requests.put(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field(data_endpoint, counter_field) == 1
    assert read_field("/users/me", "rating", author_token) == expected_rating
    assert_ok(
        requests.put(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field(data_endpoint, counter_field) == 1

    # Взаимоисключение: установка перезаписывает противоположную реакцию.
    assert_ok(
        requests.put(
            f"{LOCALHOST}{base}/{opposite}",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field(data_endpoint, counter_field) == 1
    assert read_field(data_endpoint, opposite_field) == 0

    # Изоляция между разными сущностями.
    if other_entity_id is not None:
        other_base = _base_path(resource, other_entity_id)
        assert_ok(
            requests.put(
                f"{LOCALHOST}{other_base}/{reaction}",
                headers=reader_headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
        assert read_field(data_endpoint, counter_field) == 1
        assert read_field(f"{other_base}/data", counter_field) == 1


def assert_reaction_delete_contract(
    *,
    resource: ResourceKind,
    reaction: ReactionKind,
    entity_id: int,
    author_token: str,
    reader_token: str,
) -> None:
    """Проверяет DELETE /<resource>/{id}/<reaction>: авторизация, 404,
    идемпотентность, возврат рейтинга и сохранность противоположной реакции.
    """
    opposite: ReactionKind = "dislike" if reaction == "like" else "like"
    counter_field = f"{reaction}s"
    opposite_field = f"{opposite}s"
    base = _base_path(resource, entity_id)
    endpoint = f"{base}/{reaction}"
    missing_endpoint = f"{_base_path(resource, entity_id + 1000)}/{reaction}"
    data_endpoint = f"{base}/data"
    reader_headers = auth_headers(reader_token)

    check_endpoint_structure(endpoint, "delete")

    assert_error(
        requests.delete(LOCALHOST + endpoint, timeout=REQUEST_TIMEOUT_S),
        "invalid-token",
        "Missing or invalid token",
    )
    assert_error(
        requests.delete(
            LOCALHOST + missing_endpoint,
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        "not-found",
        f"Cannot find {resource} with id: {entity_id + 1000}",
    )

    # Снятие отсутствующей реакции (в т.ч. на свой объект) идемпотентно даёт 204.
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint,
            headers=auth_headers(author_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Снятие своей реакции обнуляет счётчик и рейтинг автора.
    assert_ok(
        requests.put(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field(data_endpoint, counter_field) == 0
    assert read_field("/users/me", "rating", author_token) == 0

    # DELETE одного типа реакции не снимает противоположную реакцию (ADR 0026).
    assert_ok(
        requests.put(
            f"{LOCALHOST}{base}/{opposite}",
            headers=reader_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + endpoint, headers=reader_headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )
    assert read_field(data_endpoint, opposite_field) == 1
    assert read_field(data_endpoint, counter_field) == 0
