"""
E2e-тесты общих HTTP-ошибок, авторизации и несовместимости типов токенов.
Спецификация: `REQ-SYS-003`, `REQ-AUTH-003`, `REQ-AUTH-007`, `decisions/0003`,
`decisions/0004`, `decisions/0008`, `decisions/0035`.
"""

from collections.abc import Mapping, Sequence
import os

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    WORKDIR,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
    assert_error,
    auth_headers,
)

FLASK_NOT_FOUND = (
    "The requested URL was not found on the server. If you entered the URL manually "
    "please check your spelling and try again."
)


def _assert_flask_problem(answer: requests.Response, code: int, detail: str) -> None:
    assert answer.status_code == code, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == "about:blank", problem
    assert problem["status"] == code, problem
    assert problem["detail"] == detail, problem


def test_flask_routing_errors_and_log_files() -> None:
    """REQ-SYS-003, decisions/0035: 404/405 Problem Details, удалённый GET /articles
    и отсутствие устаревшего `db_api.log`.
    """
    for path in (
        "/no-such-path",
        "/articles/abc",
        f"/articles/{2**31}",
        f"/articles/{10**30}",
        f"/articles/{10**310}",
    ):
        _assert_flask_problem(
            requests.get(LOCALHOST + path, timeout=REQUEST_TIMEOUT_S),
            404,
            FLASK_NOT_FOUND,
        )

    for method in ("PATCH", "GET"):
        answer = requests.request(
            method, LOCALHOST + "/articles", timeout=REQUEST_TIMEOUT_S
        )
        _assert_flask_problem(
            answer, 405, "The method is not allowed for the requested URL."
        )
        assert "POST" in answer.headers["Allow"]
        assert "GET" not in answer.headers["Allow"]

    assert os.path.exists(os.path.join(WORKDIR, "log", "server_api.log"))
    assert not os.path.exists(os.path.join(WORKDIR, "log", "db_api.log"))


def test_authorization_headers_and_token_type_isolation(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    """REQ-AUTH-003, REQ-AUTH-007: обязательная и опциональная авторизация,
    отказ на битых заголовках без отката к гостю и разделение access/refresh токенов.
    """
    _, _, _, _, access_token, refresh_token = add_user()
    article_id = add_article(access_token)
    comment_id = add_comment(access_token, article_id)

    # Неверные форматы заголовка Authorization на required-эндпоинте.
    for authorization in (
        access_token,
        f"Basic {access_token}",
        f"bearer {access_token}",
        "Bearer",
        "Bearer ",
        "Bearer unknown",
        "Bearer " + "x" * 5000,
    ):
        assert_error(
            requests.post(
                LOCALHOST + "/auth/logout-all",
                headers={"Authorization": authorization},
                timeout=REQUEST_TIMEOUT_S,
            ),
            "invalid-token",
            "Missing or invalid token",
        )

    # Типы токенов не взаимозаменяемы (REQ-AUTH-003).
    assert_error(
        requests.post(
            LOCALHOST + "/auth/logout-all",
            headers=auth_headers(refresh_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "invalid-token",
        "Missing or invalid token",
    )
    assert_error(
        requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": access_token},
            timeout=REQUEST_TIMEOUT_S,
        ),
        "invalid-token",
        "Missing or invalid token",
    )

    # Optional-эндпоинты: без заголовка 200, с битым/пустым заголовком -> 401.
    endpoints: list[
        tuple[str, Mapping[str, str | int | Sequence[str | int]] | None]
    ] = [
        ("/articles/popular", None),
        ("/articles/new", None),
        (f"/articles/{article_id}", None),
        (f"/articles/{article_id}/data", {"requested_data": ["likes"]}),
        (f"/comments/{comment_id}", None),
        (f"/comments/{comment_id}/data", {"requested_data": ["likes"]}),
    ]
    for path, params in endpoints:
        assert (
            requests.get(
                LOCALHOST + path, params=params, timeout=REQUEST_TIMEOUT_S
            ).status_code
            == 200
        )
        for authorization in (
            "",
            "Bearer",
            "Bearer ",
            f"Basic {access_token}",
            f"bearer {access_token}",
            "invalid",
        ):
            assert_error(
                requests.get(
                    LOCALHOST + path,
                    params=params,
                    headers={"Authorization": authorization},
                    timeout=REQUEST_TIMEOUT_S,
                ),
                "invalid-token",
                "Missing or invalid token",
            )

    # Неудачные попытки не задели настоящую сессию.
    assert (
        requests.post(
            LOCALHOST + "/auth/logout-all",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        ).status_code
        == 204
    )
