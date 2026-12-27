"""
Этот файл служит для хранения e2e-тестов ошибок, общих для всех API-методов: их
выдаёт Flask или авторизация ещё до логики метода, поэтому своего файла ресурса у
них нет.
"""

from collections.abc import Mapping, Sequence
import os

import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    WORKDIR,
    assert_error,
    auth_headers,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
)

FLASK_NOT_FOUND = (
    "The requested URL was not found on the server. If you entered the URL manually "
    "please check your spelling and try again."
)


def _assert_flask_problem(answer: requests.Response, code: int, detail: str) -> None:
    """Проверяет ошибку самого Flask: у неё нет нашего ErrorType, поэтому `type`
    равен "about:blank" (см. shared.handle_http_exception).

    Args:
        answer: ответ сервера.
        code: ожидаемый HTTP-код.
        detail: ожидаемый текст ошибки.

    Returns:
        None
    """
    assert answer.status_code == code, answer.text
    assert answer.headers["Content-Type"] == "application/problem+json"
    problem = answer.json()
    assert problem["type"] == "about:blank", problem
    assert problem["status"] == code, problem
    assert problem["detail"] == detail, problem


def test_unknown_path() -> None:
    _assert_flask_problem(
        requests.get(LOCALHOST + "/no-such-path", timeout=REQUEST_TIMEOUT_S),
        404,
        FLASK_NOT_FOUND,
    )


def test_path_with_wrong_id_type() -> None:
    _assert_flask_problem(
        requests.get(LOCALHOST + "/articles/abc", timeout=REQUEST_TIMEOUT_S),
        404,
        FLASK_NOT_FOUND,
    )


def test_id_larger_than_column() -> None:
    # Значения больше 32-bit INT (включая >= 10**309, вызывающие MySQL 1367)
    # отсекаются URL-конвертером Flask до входа в обработчик и обращения к БД.
    for article_id in (2**31, 10**30, 10**310):
        _assert_flask_problem(
            requests.get(
                f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
            ),
            404,
            FLASK_NOT_FOUND,
        )


def test_wrong_method_lists_allowed_ones() -> None:
    answer = requests.patch(LOCALHOST + "/articles", timeout=REQUEST_TIMEOUT_S)

    _assert_flask_problem(
        answer, 405, "The method is not allowed for the requested URL."
    )
    assert "POST" in answer.headers["Allow"]
    assert "GET" not in answer.headers["Allow"]


def test_malformed_authorization_header(add_user: AddUserFixture) -> None:
    _, _, _, _, access_token, _ = add_user()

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

    # Проверка, что неудачные попытки не задели настоящую сессию.
    answer = requests.post(
        LOCALHOST + "/auth/logout-all",
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert answer.status_code == 204


def test_optional_auth_malformed_authorization_header(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
) -> None:
    _, _, _, _, access_token, _ = add_user()
    article_id = add_article(access_token)
    comment_id = add_comment(access_token, article_id)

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

    # Без заголовка Authorization все эндпоинты с optional_auth доступны анонимно.
    for path, params in endpoints:
        answer = requests.get(
            LOCALHOST + path,
            params=params,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert answer.status_code == 200, answer.text

    # Переданный, но пустой или некорректный заголовок Authorization должен
    # возвращать 401, а не тихо откатываться к анонимному режиму.
    for path, params in endpoints:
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


def test_refresh_token_is_not_accepted_as_access_token(
    add_user: AddUserFixture,
) -> None:
    _, _, _, _, _, refresh_token = add_user()

    assert_error(
        requests.post(
            LOCALHOST + "/auth/logout-all",
            headers=auth_headers(refresh_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        "invalid-token",
        "Missing or invalid token",
    )


def test_access_token_is_not_accepted_as_refresh_token(
    add_user: AddUserFixture,
) -> None:
    _, _, _, _, access_token, _ = add_user()

    assert_error(
        requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": access_token},
            timeout=REQUEST_TIMEOUT_S,
        ),
        "invalid-token",
        "Missing or invalid token",
    )


def test_server_does_not_create_db_api_log() -> None:
    assert os.path.exists(os.path.join(WORKDIR, "log", "server_api.log"))
    assert not os.path.exists(os.path.join(WORKDIR, "log", "db_api.log"))
