"""
Этот файл служит для хранения тестов на API-методы пути /tags/blacklist:
постановка (PUT) и снятие (DELETE) блокировки тега.
"""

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
    AddUserFixture,
)

ENDPOINT = "/tags/blacklist"


def test_tags_blacklist_put(add_user: AddUserFixture) -> None:
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(ENDPOINT, "put")
    assert_preflight_allows(ENDPOINT, "PUT")
    assert_preflight_allows(ENDPOINT, "DELETE")

    # Проверка, что без токена нельзя заблокировать тег.
    assert_error(
        requests.put(
            LOCALHOST + ENDPOINT, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что пустой, невидимый, слишком длинный или содержащий управляющие
    # символы тег отклоняется с 422.
    for invalid_tag in ("", "   ", "\u200b", "tag\n", "б" * 65):
        assert_error(
            requests.put(
                LOCALHOST + ENDPOINT,
                params={"tag": invalid_tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            "Wrong request parameters structure",
        )

    # Проверка, что тег со спецсимволами и предельной длины 64 символа сохраняются.
    special_tag = "spoiler/leak?x=1"
    max_len_tag = "б" * 64
    for tag in (special_tag, max_len_tag):
        assert_ok(
            requests.put(
                LOCALHOST + ENDPOINT,
                params={"tag": tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            204,
        )
    blocked_tags = read_field("/users/me", "blocked_tags", access_token)
    assert isinstance(blocked_tags, list)
    assert sorted(blocked_tags) == sorted([special_tag, max_len_tag])

    # Проверка идемпотентности: повторный PUT не дублирует и не снимает блокировку.
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": special_tag},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    blocked_tags = read_field("/users/me", "blocked_tags", access_token)
    assert isinstance(blocked_tags, list)
    assert sorted(blocked_tags) == sorted([special_tag, max_len_tag])

    # Проверка, что блокировка снимает существующую подписку на этот же тег
    # (без учёта регистра по collation MySQL).
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/subscription",
            params={"tag": "News"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": "news"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_tags", access_token) == []
    blocked_tags_after = read_field("/users/me", "blocked_tags", access_token)
    assert isinstance(blocked_tags_after, list)
    assert "News" in blocked_tags_after


def test_tags_blacklist_delete(add_user: AddUserFixture) -> None:
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(ENDPOINT, "delete")

    # Проверка, что без токена нельзя снять блокировку тега.
    assert_error(
        requests.delete(
            LOCALHOST + ENDPOINT, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что невалидный тег отклоняется с 422.
    for invalid_tag in ("", "   ", "б" * 65):
        assert_error(
            requests.delete(
                LOCALHOST + ENDPOINT,
                params={"tag": invalid_tag},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            ),
            "validation",
            "Wrong request parameters structure",
        )

    # Проверка, что снятие отсутствующей блокировки идемпотентно даёт 204.
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "missing"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что блокировка снимается (в т.ч. со спецсимволами и в другом регистре).
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": "Spoiler/Leak"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "spoiler/leak"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "blocked_tags", access_token) == []

    # Проверка, что DELETE блокировки не затрагивает активную подписку на тег.
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/subscription",
            params={"tag": "guides"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "guides"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_tags", access_token) == ["guides"]
