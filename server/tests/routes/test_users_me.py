"""
Этот файл служит для хранения тестов на API-методы пути /users/me: чтение (GET),
изменение (PATCH) и удаление (DELETE) данных пользователя.
"""

import requests

from tests.helpers import (
    BAD_BODY_ERROR,
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddArticle,
    AddComment,
    AddUser,
    assert_error,
    assert_ok,
    assert_preflight_allows,
    auth_headers,
    check_endpoint_structure,
    read_field,
    read_server_log,
)

ENDPOINT = "/users/me"


def test_users_me_get(add_user: AddUser) -> None:
    check_endpoint_structure(ENDPOINT, "get")

    _, _, _, _, access_token, _ = add_user()

    # happy path
    requested_data = [
        "nickname",
        "email",
        "name_history",
        "avatar",
        "blocked_tags",
        "creation_date",
        "rating",
    ]
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": requested_data},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert "nickname" in answer.json()
    assert "email" in answer.json()
    assert "name_history" in answer.json()
    assert "avatar" in answer.json()
    assert "creation_date" in answer.json()
    assert "rating" in answer.json()

    # Проверка, что без токена профиль не получить.
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": requested_data},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")


def test_users_me_patch(add_user: AddUser) -> None:
    check_endpoint_structure(ENDPOINT, "patch")
    assert_preflight_allows(ENDPOINT, "PATCH")

    own_username, _, user_name, _, access_token, _ = add_user()
    headers = auth_headers(access_token)

    # happy path
    nickname = "new_name"
    avatar = "avatar_link"
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"nickname": nickname, "avatar": avatar},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    requested_data = ["nickname", "name_history", "avatar"]
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": requested_data},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json()["nickname"] == nickname
    assert answer.json()["name_history"] == [user_name]
    assert answer.json()["avatar"] == avatar

    # Проверка, что непереданные поля не меняются, а многострочный description
    # с \n/\r/\t допустим.
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"description": "строка 1\nстрока 2\r\n\tотступ"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": ["nickname", "description", "avatar"]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json()["nickname"] == nickname
    assert answer.json()["description"] == "строка 1\nстрока 2\r\n\tотступ"
    assert answer.json()["avatar"] == avatar

    # subscriptions and blacklists (tags and users)
    other_username, _, _, _, _, _ = add_user()
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={
            "sub-tags": ["tag1", "tag2"],
            "blocked-tags": ["tag3"],
            "sub-users": [other_username],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    requested_data = ["sub_tags", "blocked_tags", "sub_users", "blocked_users"]
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": requested_data},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert sorted(answer.json()["sub_tags"]) == ["tag1", "tag2"]
    assert answer.json()["blocked_tags"] == ["tag3"]
    assert answer.json()["sub_users"] == [other_username]
    assert answer.json()["blocked_users"] == []

    # blocking a user must remove any existing subscription to them, and vice versa
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"blocked-users": [other_username]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": ["sub_users", "blocked_users"]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json()["sub_users"] == []
    assert answer.json()["blocked_users"] == [other_username]

    # Проверка, что повторные подписка и блокировка не являются ошибкой.
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={
            "sub-tags": ["tag1", "tag1"],
            "blocked-tags": ["tag3"],
            "blocked-users": [other_username],
        },
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"sub-users": [other_username]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"sub-users": [other_username]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что нельзя подписаться на себя или заблокировать себя (в том числе
    # в другом регистре), а частичные изменения запроса откатываются.
    for field in ("sub-users", "blocked-users"):
        for target in (own_username, own_username.upper()):
            answer = requests.patch(
                LOCALHOST + ENDPOINT,
                json={"avatar": "rolled_back", field: [target]},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            )
            assert_error(
                answer, "forbidden", "User cannot subscribe to or block themselves"
            )
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": ["sub_users", "blocked_users", "avatar"]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert own_username not in answer.json()["sub_users"]
    assert own_username not in answer.json()["blocked_users"]
    assert answer.json()["avatar"] == avatar

    # Подписка и блокировка другого пользователя в верхнем регистре сохраняют
    # канонический username в нижнем регистре.
    for field, read_key in (
        ("sub-users", "sub_users"),
        ("blocked-users", "blocked_users"),
    ):
        answer = requests.patch(
            LOCALHOST + ENDPOINT,
            json={field: [other_username.upper()]},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(answer, 204)
        assert read_field(ENDPOINT, read_key, access_token) == [other_username]

    # Проверка, что лимиты длины работают и в PATCH: значения предельной длины
    # сохраняются (слишком длинные отвергает check_endpoint_structure).
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"sub-tags": ["т" * 512], "blocked-tags": ["б" * 512]},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что на несуществующего (в том числе пустого) пользователя нельзя
    # подписаться или заблокировать его, а частичные изменения запроса откатываются.
    for field in ("sub-users", "blocked-users"):
        for target in ("nobody", ""):
            answer = requests.patch(
                LOCALHOST + ENDPOINT,
                json={"avatar": "rolled_back", field: [target]},
                headers=headers,
                timeout=REQUEST_TIMEOUT_S,
            )
            detail = f"Cannot find user with username: {target}"
            assert_error(answer, "validation", detail)
            assert answer.json()["errors"] == [
                {"pointer": f"/{field}", "detail": detail}
            ]
    assert read_field(ENDPOINT, "avatar", access_token) == avatar

    # Проверка, что PATCH применяет те же правила, что регистрация, и не меняет поля.
    for invalid in (
        {"nickname": "   "},
        {"sub-tags": ["tag", " "]},
        {"blocked-tags": ["\u200b"]},
    ):
        answer = requests.patch(
            LOCALHOST + ENDPOINT,
            json={"avatar": "rolled_back", **invalid},
            headers=headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "validation", "Wrong request parameters structure")
    assert read_field(ENDPOINT, "avatar", access_token) == avatar

    # Проверка, что пустой avatar сбрасывает ссылку без ошибки.
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"avatar": ""},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    assert read_field(ENDPOINT, "avatar", access_token) == ""

    # Проверка, что email через PATCH /users/me больше не принимается (перенесён
    # в PUT /users/me/email с проверкой пароля).
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"email": "new_email@email.email"},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [{"pointer": "/email", "detail": "unknown field"}]

    # Проверка, что можно вернуться к прежнему nickname.
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"nickname": user_name},
        headers=headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)
    assert read_field(ENDPOINT, "nickname", access_token) == user_name
    history = read_field(ENDPOINT, "name_history", access_token)
    assert isinstance(history, list)
    assert sorted(history) == sorted([nickname, user_name])

    # Проверка, что без токена профиль не обновить.
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"nickname": nickname, "avatar": avatar},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что валидный пустой объект {} принимается как no-op (204),
    # а битый JSON или неверный Content-Type возвращают 400 даже с токеном.
    answer = requests.patch(
        LOCALHOST + ENDPOINT, json={}, headers=headers, timeout=REQUEST_TIMEOUT_S
    )
    assert_ok(answer, 204)
    assert read_field(ENDPOINT, "nickname", access_token) == user_name
    for bad_body in ("{broken", "[1, 2]", ""):
        answer = requests.patch(
            LOCALHOST + ENDPOINT,
            data=bad_body,
            headers={**headers, "Content-Type": "application/json"},
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "bad-request", BAD_BODY_ERROR)
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        data='{"nickname": "x"}',
        headers={**headers, "Content-Type": "text/plain"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "bad-request", BAD_BODY_ERROR)


def test_users_me_delete(add_user: AddUser, add_article: AddArticle) -> None:
    check_endpoint_structure(ENDPOINT, "delete")
    assert_preflight_allows(ENDPOINT, "DELETE")
    username, password, nickname, email, access_token, refresh_token = add_user()
    _, _, _, _, follower_token, _ = add_user()
    article_id = add_article(access_token)
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"sub-users": [username]},
        headers=auth_headers(follower_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что без токена аккаунт не удалить.
    answer = requests.delete(
        LOCALHOST + ENDPOINT, json={"password": password}, timeout=REQUEST_TIMEOUT_S
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что с неверным паролем аккаунт не удаляется.
    answer = requests.delete(
        LOCALHOST + ENDPOINT,
        json={"password": "wrong_password"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "forbidden", "Incorrect password")
    assert read_field(ENDPOINT, "nickname", access_token) == nickname

    # happy path
    answer = requests.delete(
        LOCALHOST + ENDPOINT,
        json={"password": password},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Проверка, что пароль из тела DELETE не попал в лог.
    assert password not in read_server_log()

    # Проверка, что все токены удалённого аккаунта отозваны.
    answer = requests.get(
        LOCALHOST + ENDPOINT,
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")
    answer = requests.post(
        LOCALHOST + "/auth/refresh",
        json={"refresh_token": refresh_token},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-token", "Missing or invalid token")

    # Проверка, что в удалённый аккаунт нельзя войти.
    answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": username, "password": password},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "invalid-credentials", "Incorrect login or password")

    # Проверка, что username и email удалённого аккаунта остаются занятыми.
    for new_username, new_email, detail in (
        (username, "new@test.test", f"User with username {username} already exists"),
        ("new", email, f"User with email {email} already exists"),
    ):
        answer = requests.post(
            LOCALHOST + "/users",
            json={
                "username": new_username,
                "nickname": "nickname",
                "email": new_email,
                "password": password,
            },
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(answer, "conflict", detail)

    # Проверка, что статья осталась, но данных автора в ней нет.
    article = requests.get(
        f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
    ).json()["article"]
    assert article["author_preview"] == {"is_deleted": True}
    page = requests.get(
        LOCALHOST + "/articles", params={"indexes": 0}, timeout=REQUEST_TIMEOUT_S
    ).json()["pages"]
    assert page["0"][0]["author_preview"] == {"is_deleted": True}

    # Проверка, что подписка на удалённый аккаунт снята и оформить её нельзя.
    assert read_field(ENDPOINT, "sub_users", follower_token) == []
    answer = requests.patch(
        LOCALHOST + ENDPOINT,
        json={"sub-users": [username]},
        headers=auth_headers(follower_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(
        answer, "validation", "Cannot find user with username: tester_username_0"
    )


def test_users_me_delete_keeps_user_comment(
    add_user: AddUser, add_article: AddArticle, add_comment: AddComment
) -> None:
    username, password, _, _, access_token, _ = add_user()
    _, _, _, _, author_token, _ = add_user()
    article_id = add_article(author_token)
    comment_id = add_comment(access_token, article_id)

    answer = requests.delete(
        LOCALHOST + ENDPOINT,
        json={"password": password},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 204)

    # Согласно decisions/0005-soft-delete.md комментарии удалённого пользователя
    # остаются в статье и сохраняют author_username (у них нет author_preview).
    answer = requests.get(
        f"{LOCALHOST}/articles/{article_id}", timeout=REQUEST_TIMEOUT_S
    )
    assert_ok(answer)
    article = answer.json()["article"]
    assert article["comments_count"] == 1
    assert len(article["comments"]) == 1
    comment_node = article["comments"][0]
    assert comment_node["id"] == comment_id
    assert comment_node["is_deleted"] is False
    assert comment_node["author_username"] == username
    assert "text" in comment_node

    answer = requests.get(
        f"{LOCALHOST}/comments/{comment_id}",
        params={"requested_data": "likes"},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert answer.json() == {"likes": 0}
