"""
Этот файл служит для хранения тестов на API-методы пути /tags/subscription:
оформление (PUT) и снятие (DELETE) подписки на тег.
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

ENDPOINT = "/tags/subscription"


def test_tags_subscription_put(add_user: AddUserFixture) -> None:
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(ENDPOINT, "put")
    assert_preflight_allows(ENDPOINT, "PUT")
    assert_preflight_allows(ENDPOINT, "DELETE")

    # Проверка, что без токена нельзя подписаться на тег.
    assert_error(
        requests.put(
            LOCALHOST + ENDPOINT, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что пустой, невидимый, слишком длинный или содержащий управляющие
    # символы тег отклоняется с 422.
    for invalid_tag in ("", "   ", "\u200b", "tag\n", "т" * 65):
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

    # Проверка, что тег со спецсимволами ('/', '?', '#') и тег предельной длины
    # 64 символа успешно сохраняются.
    special_tag = "C/C++?v=1#rpg"
    max_len_tag = "т" * 64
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
    sub_tags = read_field("/users/me", "sub_tags", access_token)
    assert isinstance(sub_tags, list)
    assert sorted(sub_tags) == sorted([special_tag, max_len_tag])

    # Проверка идемпотентности: повторный PUT не дублирует и не отменяет подписку.
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": special_tag},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    sub_tags = read_field("/users/me", "sub_tags", access_token)
    assert isinstance(sub_tags, list)
    assert sorted(sub_tags) == sorted([special_tag, max_len_tag])

    # Проверка, что подписка снимает существующую блокировку этого же тега
    # (без учёта регистра по collation MySQL).
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/blacklist",
            params={"tag": "Games"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": "games"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "blocked_tags", access_token) == []
    sub_tags_after = read_field("/users/me", "sub_tags", access_token)
    assert isinstance(sub_tags_after, list)
    assert "Games" in sub_tags_after


def test_tags_subscription_delete(add_user: AddUserFixture) -> None:
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)
    check_endpoint_structure(ENDPOINT, "delete")

    # Проверка, что без токена нельзя снять подписку на тег.
    assert_error(
        requests.delete(
            LOCALHOST + ENDPOINT, params={"tag": "rpg"}, timeout=REQUEST_TIMEOUT_S
        ),
        "invalid-token",
        "Missing or invalid token",
    )

    # Проверка, что невалидный тег отклоняется с 422.
    for invalid_tag in ("", "   ", "т" * 65):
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

    # Проверка, что снятие отсутствующей подписки идемпотентно даёт 204.
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "missing"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что подписка снимается (в т.ч. со спецсимволами и в другом регистре).
    assert_ok(
        requests.put(
            LOCALHOST + ENDPOINT,
            params={"tag": "Action/RPG"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "action/rpg"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "sub_tags", access_token) == []

    # Проверка, что DELETE подписки не затрагивает активную блокировку тега.
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/blacklist",
            params={"tag": "spoilers"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.delete(
            LOCALHOST + ENDPOINT,
            params={"tag": "spoilers"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "blocked_tags", access_token) == ["spoilers"]
