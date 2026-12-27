"""
Этот файл служит для хранения e2e-тестов атомарности API-методов с несколькими
записями в БД: если запрос завершился ошибкой, ни одна строка ни одной таблицы не
меняется. Проверка общая для многих ресурсов, поэтому у неё отдельный файл. Правило и
способ проверки описаны в decisions/0009-api-atomicity.md.
"""

from collections.abc import Mapping

import pytest
import requests

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    assert_ok,
    auth_headers,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
    FailWriteFixture,
    ReadAllRowsFixture,
)

ARTICLE_BODY = {
    "title": "title",
    "preview_text": "test preview",
    "preview_image": "https://cdn.example.com/ref.png",
    "tags": ["tag1", "tag2"],
    "body": [{"type": "text", "content": "text"}],
}


def _assert_unexpected_error(answer: requests.Response) -> None:
    """Проверяет, что запрос дошёл до сбоя записи и вернул 500.

    Без этой проверки тест прошёл бы и тогда, когда метод отклонил запрос раньше и
    до записи вообще не дошёл.

    Args:
        answer: ответ сервера.

    Returns:
        None
    """
    assert_error(answer, "internal-error", "Unexpected error")


def _patch_me(access_token: str, body: Mapping[str, object]) -> requests.Response:
    """Отправляет PATCH /users/me.

    Args:
        access_token: токен пользователя.
        body: тело запроса.

    Returns:
        Ответ сервера.
    """
    return requests.patch(
        LOCALHOST + "/users/me",
        json=dict(body),
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )


def test_articles_post_duplicate_tags_keeps_nothing(
    add_user: AddUserFixture, read_all_rows: ReadAllRowsFixture
) -> None:
    access_token = add_user()[4]
    before = read_all_rows()

    # Проверка, что ошибка в тегах откатывает уже записанные статью и её предпоказ
    answer = requests.post(
        LOCALHOST + "/articles",
        json={**ARTICLE_BODY, "tags": ["tag", "tag"]},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Article tags must be unique")
    assert read_all_rows() == before


def test_articles_post_failed_write_keeps_nothing(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    access_token = add_user()[4]
    fail_write("INSERT", "article_tags")
    before = read_all_rows()

    # Проверка, что сбой последней записи откатывает статью и её предпоказ
    answer = requests.post(
        LOCALHOST + "/articles",
        json=ARTICLE_BODY,
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


@pytest.mark.parametrize(
    "resource, reaction, opposite",
    [
        ("article", "like", "dislike"),
        ("article", "dislike", "like"),
        ("comment", "like", "dislike"),
        ("comment", "dislike", "like"),
    ],
)
def test_reaction_put_failed_write_keeps_previous_reaction(
    add_user: AddUserFixture,
    add_article: AddArticleFixture,
    add_comment: AddCommentFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
    resource: str,
    reaction: str,
    opposite: str,
) -> None:
    author_token = add_user()[4]
    reader_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    path = (
        f"/articles/{article_id}"
        if resource == "article"
        else f"/comments/{comment_id}"
    )
    answer = requests.put(
        f"{LOCALHOST}{path}/{opposite}",
        headers=auth_headers(reader_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    # Переключение реакции идёт единым INSERT ... ON DUPLICATE KEY UPDATE в
    # `{resource}_reactions`; триггер BEFORE INSERT в MySQL срабатывает до
    # ветки UPDATE и откатывает всю транзакцию.
    fail_write("INSERT", f"{resource}_reactions")
    before = read_all_rows()

    # Проверка, что новая реакция и снятие прежней применяются только вместе
    answer = requests.put(
        f"{LOCALHOST}{path}/{reaction}",
        headers=auth_headers(reader_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_auth_login_failed_write_keeps_nothing(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    username, password, *_ = add_user()
    fail_write("INSERT", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что без refresh token не остаётся и выпущенного access token
    answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": username, "password": password},
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_auth_refresh_failed_write_keeps_old_token(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    refresh_token = add_user()[5]
    fail_write("INSERT", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что сбой ротации не лишает пользователя действующего refresh token
    answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_auth_logout_failed_write_keeps_session(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    access_token, refresh_token = add_user()[4:6]
    fail_write("DELETE", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что сессия не остаётся наполовину завершённой
    answer = requests.post(
        LOCALHOST + "/auth/logout",
        json={"refresh_token": refresh_token},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_auth_logout_all_failed_write_keeps_sessions(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    access_token = add_user()[4]
    fail_write("DELETE", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что access token не отзывается отдельно от refresh token
    answer = requests.post(
        LOCALHOST + "/auth/logout-all",
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_users_me_patch_failed_write_keeps_profile(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    access_token = add_user()[4]
    fail_write("UPDATE", "users")
    before = read_all_rows()
    body = {
        "nickname": "new_nickname",
        "avatar": "https://cdn.example.com/new_avatar.png",
        "description": "new_description",
    }

    # Проверка, что сбой обновления users откатывает запись в user_name_history
    answer = _patch_me(access_token, body)
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_users_me_delete_failed_write_keeps_account(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    username, password, _, _, access_token, _ = add_user()
    follower_token = add_user()[4]
    blocker_token = add_user()[4]
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{username}/subscription",
            headers=auth_headers(follower_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.put(
            f"{LOCALHOST}/users/{username}/blacklist",
            headers=auth_headers(blocker_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    fail_write("DELETE", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что аккаунт, связи с ним и токены удаляются только вместе
    answer = requests.delete(
        LOCALHOST + "/users/me",
        json={"password": password},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before


def test_users_me_password_put_failed_write_keeps_password(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    _, password, _, _, access_token, _ = add_user()
    fail_write("DELETE", "refresh_tokens")
    before = read_all_rows()

    # Проверка, что новый пароль не вступает в силу, пока старые сессии не отозваны
    answer = requests.put(
        LOCALHOST + "/users/me/password",
        json={"previous_password": password, "new_password": "new_password"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    _assert_unexpected_error(answer)
    assert read_all_rows() == before
