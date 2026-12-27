"""
E2E-тесты запрета крайних пробельных и невидимых символов в тегах:
публикация статей (`POST /articles`), подписки и чёрный список тегов
(`/tags/subscription`, `/tags/blacklist`), а также фильтры ленты (`GET /articles`).
"""

from collections.abc import Callable

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
)

EDGE_WHITESPACE_TAGS = (" RPG", "RPG ", "RPG\u00a0", "RPG\u200b", "\u3164RPG")


def test_tag_edge_whitespace_rejected_and_blacklist_cannot_be_bypassed(
    add_user: Callable[[], tuple[str, str, str, str, str, str]],
) -> None:
    _, _, _, _, access_token, _ = add_user()
    headers = auth_headers(access_token)

    # Пользователь блокирует тег "RPG".
    assert_ok(
        requests.put(
            LOCALHOST + "/tags/blacklist",
            params={"tag": "RPG"},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Попытка опубликовать статью с дубликатом через пробел ["RPG", "RPG "]
    # или с невидимым символом по краю отклоняется с 422.
    for bad_tags, expected_index in (
        (["RPG", "RPG "], 1),
        (["RPG "], 0),
        ([" RPG"], 0),
        (["RPG\u200b"], 0),
        (["\u3164RPG"], 0),
    ):
        resp = requests.post(
            LOCALHOST + "/articles",
            json={
                "title": "Whitespace tag test",
                "body": [{"type": "text", "content": "content"}],
                "preview_text": "preview",
                "tags": bad_tags,
            },
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(resp, "validation", "Wrong request parameters structure")
        assert resp.json()["errors"] == [
            {
                "pointer": f"/tags/{expected_index}",
                "detail": "items must not have leading or trailing whitespace",
            }
        ]

    # Подписки и блокировки (PUT/DELETE) также отклоняют крайние пробелы и
    # невидимые символы с 422.
    for endpoint in ("/tags/subscription", "/tags/blacklist"):
        for method in (requests.put, requests.delete):
            for bad_tag in EDGE_WHITESPACE_TAGS:
                resp = method(
                    LOCALHOST + endpoint,
                    params={"tag": bad_tag},
                    headers=headers,
                    timeout=REQUEST_TIMEOUT_S,
                )
                assert_error(resp, "validation", "Wrong request parameters structure")
                assert resp.json()["errors"] == [
                    {
                        "pointer": "/tag",
                        "detail": "must not have leading or trailing whitespace",
                    }
                ]

    # Теги с внутренним пробелом ("Action RPG") разрешены и корректно фильтруются.
    create_resp = requests.post(
        LOCALHOST + "/articles",
        json={
            "title": "Action RPG review",
            "body": [{"type": "text", "content": "content"}],
            "preview_text": "preview",
            "tags": ["Action RPG"],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(create_resp, 201)
    article_id = create_resp.json()["article_id"]

    # Статья с заблокированным тегом "RPG" создаётся, но скрыта в ленте.
    blocked_resp = requests.post(
        LOCALHOST + "/articles",
        json={
            "title": "Blocked RPG article",
            "body": [{"type": "text", "content": "content"}],
            "preview_text": "preview",
            "tags": ["RPG"],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(blocked_resp, 201)
    blocked_article_id = blocked_resp.json()["article_id"]

    # Фильтр лент статей по "Action RPG" находит статью, а заблокированный
    # тег "RPG" не просачивается.
    feed_resp = requests.get(
        LOCALHOST + "/articles/new",
        params={"include_tags": "Action RPG"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(feed_resp, 200)
    ids = [item["id"] for item in feed_resp.json()["articles"]]
    assert article_id in ids
    assert blocked_article_id not in ids

    # Фильтры include_tags и exclude_tags во всех трёх лентах отклоняют крайние пробелы.
    for feed_endpoint in ("/articles/popular", "/articles/new", "/articles/personal"):
        for param_name in ("include_tags", "exclude_tags"):
            for bad_tag in EDGE_WHITESPACE_TAGS:
                resp = requests.get(
                    LOCALHOST + feed_endpoint,
                    params={param_name: bad_tag},
                    headers=headers,
                    timeout=REQUEST_TIMEOUT_S,
                )
                assert_error(resp, "validation", "Wrong request parameters structure")
                assert resp.json()["errors"] == [
                    {
                        "pointer": f"/{param_name}/0",
                        "detail": "items must not have leading or trailing whitespace",
                    }
                ]
