"""
Этот файл служит для хранения теста на API-метод POST /users.
"""

import requests

from tests.helpers import (
    LOCALHOST,
    assert_error,
    assert_ok,
    auth_headers,
    check_endpoint_structure,
    REQUEST_TIMEOUT_S,
)


def test_users_post() -> None:
    endpoint = "/users"
    check_endpoint_structure(endpoint, "post")

    username = "test_name_1"
    nickname = "test_name_1"
    email = "test@,test.test"
    password = "password"
    avatar = "https://cdn.example.com/avatar.png"

    # happy path
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": username,
            "nickname": nickname,
            "email": email,
            "password": password,
            "avatar": avatar,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    assert answer.json()["username"] == username

    login_answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": username, "password": password},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(login_answer)
    access_token = login_answer.json()["access_token"]

    requested_data = [
        "nickname",
        "email",
        "name_history",
        "avatar",
        "creation_date",
        "rating",
    ]
    answer = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": requested_data},
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)
    assert nickname == answer.json()["nickname"]
    assert email == answer.json()["email"]
    assert answer.json()["name_history"] == []
    assert avatar == answer.json()["avatar"]
    assert answer.json()["rating"] == 0
    assert "creation_date" in answer.json()

    # Проверка, что значения предельной длины реально сохраняются: лимиты API
    # совпадают с колонками, а длина String(n) считается в символах, а не в байтах
    # (1024 четырёхбайтовых эмодзи в description занимают 4096 байт, но укладываются
    # в String(1024)).
    long_nickname = "я" * 32
    avatar_prefix = "https://cdn.example.com/"
    max_avatar = avatar_prefix + ("a" * (2048 - len(avatar_prefix)))
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "u" * 32,
            "nickname": long_nickname,
            "email": "e" * 245 + "@test.test",
            "password": password,
            "avatar": max_avatar,
            "description": "🐸" * 1024,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)

    # Проверка, что нижние границы правил ввода проходят: кириллица в nickname
    # разрешена, многострочное description с \n/\r/\t и пустой avatar допустимы,
    # а имя unlogged_user больше не служебное.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "abc",
            "nickname": "Я",
            "email": "a@b.c",
            "password": "p" * 128,
            "avatar": "",
            "description": "строка 1\nстрока 2\r\n\tотступ",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "unlogged_user",
            "nickname": "n",
            "email": "unlogged@test.test",
            "password": "p" * 8,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer, 201)
    answer = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": "unlogged_user", "password": "p" * 8},
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(answer)

    # Проверка, что описание длиннее 1024 символов, аватар длиннее 2048 символов
    # и невалидный URL аватара отклоняются с 422.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "too_long_description",
            "nickname": "n",
            "email": "too_long@test.test",
            "password": password,
            "description": "о" * 1025,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/description", "detail": "must be at most 1024 characters"}
    ]

    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "too_long_avatar",
            "nickname": "n",
            "email": "too_long_avatar@test.test",
            "password": password,
            "avatar": max_avatar + "a",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/avatar", "detail": "must be at most 2048 characters"}
    ]

    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "bad_avatar_url",
            "nickname": "n",
            "email": "bad_avatar@test.test",
            "password": password,
            "avatar": "javascript:alert(1)",
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {"pointer": "/avatar", "detail": "must be a valid http(s) URL"}
    ]

    # username is a primary key: same username with a different email must be rejected
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": username,
            "nickname": "other_nickname",
            "email": "other_email@test.test",
            "password": password,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "conflict", "User with username test_name_1 already exists")

    # email is unique: different username with the same email must be rejected
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "other_username",
            "nickname": "other_nickname",
            "email": email,
            "password": password,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "conflict", "User with email test@,test.test already exists")

    # Заглавные буквы в username запрещены и отклоняются с 422.
    answer = requests.post(
        LOCALHOST + endpoint,
        json={
            "username": "FrogUser",
            "nickname": "Frog",
            "email": "froguser@test.test",
            "password": password,
        },
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(answer, "validation", "Wrong request parameters structure")
    assert answer.json()["errors"] == [
        {
            "pointer": "/username",
            "detail": "must contain only lowercase Latin letters, digits, _ and -",
        }
    ]
