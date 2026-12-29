"""
E2E-тесты уникальности, вечного закрепления, 7-дневного ограничения частоты смены,
атомарности и конкурентности `nickname` (`REQ-USR-001`, `REQ-USR-002`, `REQ-USR-003`,
`REQ-USR-006`, `REQ-USR-011`, `REQ-USR-012`, `REQ-SYS-003`, `REQ-SYS-009`,
`AC-02`..`AC-07`).
Решения: decisions/0034.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable

import pytest
import requests
from sqlalchemy import Engine, text

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    AddUserFixture,
    FailWriteFixture,
    ReadAllRowsFixture,
    assert_error,
    assert_ok,
    auth_headers,
    read_field,
)
from tests.security.e2e.test_concurrency import (
    _run_ordered_race,
    _wait_for_processlist,
)

CONCURRENCY_TIMEOUT_S = max(REQUEST_TIMEOUT_S, 30)
PARALLEL_RACERS = 8
TEST_USER_PASSWORD = "tester_password"


def _register_user(
    username: str, nickname: str, email: str, password: str | None = None
) -> requests.Response:
    return requests.post(
        LOCALHOST + "/users",
        json={
            "username": username,
            "nickname": nickname,
            "email": email,
            "password": TEST_USER_PASSWORD if password is None else password,
        },
        timeout=CONCURRENCY_TIMEOUT_S,
    )


def _login_user(username: str, password: str | None = None) -> str:
    resp = requests.post(
        LOCALHOST + "/auth/login",
        json={
            "username": username,
            "password": TEST_USER_PASSWORD if password is None else password,
        },
        timeout=CONCURRENCY_TIMEOUT_S,
    )
    assert_ok(resp)
    token = resp.json()["access_token"]
    assert isinstance(token, str)
    return token


def _expire_nickname_cooldown(db_engine: Engine, username: str) -> None:
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE users SET nickname_change_available_at = 1 "
                "WHERE username = :username"
            ),
            {"username": username},
        )


def _send_parallel(
    send: Callable[[int], requests.Response], count: int = PARALLEL_RACERS
) -> list[requests.Response]:
    barrier = threading.Barrier(count)
    responses: list[requests.Response | None] = [None] * count
    errors: list[Exception] = []

    def _worker(index: int) -> None:
        try:
            barrier.wait()
            responses[index] = send(index)
        except (requests.RequestException, threading.BrokenBarrierError) as exc:
            errors.append(exc)
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.abort()

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=CONCURRENCY_TIMEOUT_S + 5)
    if errors:
        raise errors[0]
    assert all(not t.is_alive() for t in threads)
    return [r for r in responses if r is not None]


def test_users_post_nickname_uniqueness_and_edge_whitespace(
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-001 / REQ-USR-006 / AC-02 / AC-06: регистрация отклоняет чужой
    текущий, прошлый и удалённый `nickname` (409) и крайние пробелы (422).
    """
    # Проверка, что крайние пробельные и невидимые символы отклоняются с 422.
    for bad_nick in (" Frog", "Frog ", "Frog\u200b", "\u3164Frog"):
        resp = _register_user("bad_nick_user", bad_nick, "bad_nick@test.test")
        assert_error(resp, "validation", "Wrong request parameters structure")
        assert resp.json()["errors"] == [
            {
                "pointer": "/nickname",
                "detail": "must not have leading or trailing whitespace",
            }
        ]

    # Проверка, что внутренние пробелы допустимы.
    assert_ok(_register_user("alice", "Жаба 🐸", "alice@test.test"), 201)
    alice_token = _login_user("alice")

    # Проверка, что смена ника закрепляет и старый, и новый ник за alice.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "two words"},
            headers=auth_headers(alice_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    before = read_all_rows()
    # Проверка, что POST /users отклоняет и текущий, и прошлый ник (с разным регистром).
    for taken in ("two words", "TWO WORDS", "Жаба 🐸", "жаба 🐸"):
        resp = _register_user("bob", taken, "bob@test.test")
        assert_error(resp, "conflict", f"User with nickname {taken} already exists")
    assert read_all_rows() == before

    # Проверка, что после мягкого удаления alice оба её ника остаются занятыми.
    assert_ok(
        requests.delete(
            LOCALHOST + "/users/me",
            json={"password": "tester_password"},
            headers=auth_headers(alice_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    before_after_delete = read_all_rows()
    for taken in ("two words", "Жаба 🐸"):
        resp = _register_user("charlie", taken, "charlie@test.test")
        assert_error(resp, "conflict", f"User with nickname {taken} already exists")
    assert read_all_rows() == before_after_delete


def test_users_me_nickname_cooldown_availability_and_atomicity(
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-002 / REQ-USR-003 / REQ-USR-012 / AC-03 / AC-04 / AC-05 / AC-06:
    полный HTTP-цикл смены ника, `nickname_change_available_at`, `429` с
    `Retry-After`, приоритет `429 > 409`, смена регистра/диакритики и откат полей.
    """
    assert_ok(_register_user("alice", "Еж", "alice@test.test"), 201)
    assert_ok(_register_user("bob", "BobOld", "bob@test.test"), 201)
    alice_token = _login_user("alice")
    bob_token = _login_user("bob")
    alice_headers = auth_headers(alice_token)

    # bob меняет ник: BobOld становится его прошлым ником.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "BobNow"},
            headers=auth_headers(bob_token),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )

    # Проверка, что до первой смены nickname_change_available_at равен null.
    assert read_field("/users/me", "nickname_change_available_at", alice_token) is None

    # Проверка, что крайние пробелы в PATCH /users/me отклоняются с 422.
    bad_resp = requests.patch(
        LOCALHOST + "/users/me",
        json={"nickname": "Ёж "},
        headers=alice_headers,
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(bad_resp, "validation", "Wrong request parameters structure")
    assert bad_resp.json()["errors"] == [
        {
            "pointer": "/nickname",
            "detail": "must not have leading or trailing whitespace",
        }
    ]

    # Проверка, что правка диакритики ("Еж" -> "Ёж") не запускает 7-дневный таймер.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "Ёж"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "nickname", alice_token) == "Ёж"
    assert read_field("/users/me", "nickname_change_available_at", alice_token) is None

    # Проверка, что конфликт по чужому текущему/прошлому нику возвращает 409 и
    # атомарно откатывает avatar/description.
    before_conflict = read_all_rows()
    for taken in ("BobNow", "bobnow", "BobOld", "bobold"):
        resp = requests.patch(
            LOCALHOST + "/users/me",
            json={
                "nickname": taken,
                "avatar": "https://cdn.example.com/should_rollback.png",
                "description": "should rollback",
            },
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(resp, "conflict", f"User with nickname {taken} already exists")
    assert read_all_rows() == before_conflict

    # Проверка, что первая смена на другой ник доступна сразу и выставляет таймер.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "AliceNew", "description": "saved"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    available_at = read_field("/users/me", "nickname_change_available_at", alice_token)
    assert isinstance(available_at, int) and available_at > round(time.time() * 1000)

    # Проверка, что в период действия таймера смена на новый ник, возврат к своему
    # прошлому ("Еж") и чужой занятый ("BobNow", приоритет 429 > 409) дают 429 с
    # Retry-After >= 1 и полностью откатывают avatar/description.
    before_429 = read_all_rows()
    for target in ("AnotherNick", "Еж", "BobNow"):
        resp = requests.patch(
            LOCALHOST + "/users/me",
            json={
                "nickname": target,
                "avatar": "https://cdn.example.com/rolled.png",
                "description": "rolled",
            },
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_error(
            resp,
            "too-many-requests",
            "Nickname can only be changed once every 7 days",
        )
        assert int(resp.headers["Retry-After"]) >= 1
    assert read_all_rows() == before_429

    # Проверка, что во время таймера разрешены повтор текущего ника, смена регистра
    # текущего ника и правка только description/avatar — и таймер не меняется.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "AliceNew", "description": "updated1"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "alicenew", "avatar": "https://cdn.example.com/ok.png"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"description": "updated2"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "nickname", alice_token) == "alicenew"
    assert (
        read_field("/users/me", "nickname_change_available_at", alice_token)
        == available_at
    )

    # После истечения 7 дней: GET возвращает null, возврат к своему прошлому нику
    # успешен (204) и устанавливает новый 7-дневный таймер.
    _expire_nickname_cooldown(db_engine, "alice")
    assert read_field("/users/me", "nickname_change_available_at", alice_token) is None
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "еж"},
            headers=alice_headers,
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    assert read_field("/users/me", "nickname", alice_token) == "еж"
    renewed_at = read_field("/users/me", "nickname_change_available_at", alice_token)
    assert isinstance(renewed_at, int) and renewed_at > round(time.time() * 1000)


def test_users_post_failed_user_nicknames_write_keeps_nothing(
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-001 / REQ-SYS-008 / AC-02 / ADR 0009: сбой последней записи
    (`INSERT INTO user_nicknames`) при регистрации откатывает вставку в `users`.
    """
    fail_write("INSERT", "user_nicknames")
    before = read_all_rows()

    resp = _register_user("atomic_user", "AtomicNick", "atomic@test.test")
    assert_error(resp, "internal-error", "Unexpected error")
    assert read_all_rows() == before


def test_users_me_patch_failed_user_nicknames_write_keeps_profile(
    add_user: AddUserFixture,
    fail_write: FailWriteFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-003 / REQ-SYS-008 / AC-03 / ADR 0009: сбой последней записи
    (`INSERT INTO user_nicknames`) при смене ника откатывает `users` и
    `user_name_history`.
    """
    access_token = add_user()[4]
    fail_write("INSERT", "user_nicknames")
    before = read_all_rows()

    resp = requests.patch(
        LOCALHOST + "/users/me",
        json={
            "nickname": "NewAtomicNick",
            "avatar": "https://cdn.example.com/a.png",
            "description": "new desc",
        },
        headers=auth_headers(access_token),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_error(resp, "internal-error", "Unexpected error")
    assert read_all_rows() == before


def test_users_post_same_nickname_concurrency(
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-001 / REQ-USR-012 / AC-07: при параллельной регистрации с одним
    `nickname` побеждает ровно один запрос (201), остальные получают 409 с точным
    сообщением по `nickname`.
    """
    responses = _send_parallel(
        lambda idx: _register_user(
            f"nick_racer_{idx}", "CyberFrog", f"nick_racer_{idx}@test.test"
        )
    )
    winners = [r for r in responses if r.status_code == 201]
    losers = [r for r in responses if r.status_code != 201]
    assert len(winners) == 1
    assert len(losers) == PARALLEL_RACERS - 1
    for loser in losers:
        assert_error(loser, "conflict", "User with nickname CyberFrog already exists")

    all_rows = read_all_rows()
    assert len(all_rows["users"]) == 1
    assert len(all_rows["user_nicknames"]) == 1


def test_users_me_patch_same_nickname_concurrency(
    add_user: AddUserFixture,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-012 / AC-07: при параллельной смене ника разных пользователей на
    один свободный `nickname` побеждает ровно один запрос (204), остальные — 409.
    """
    tokens = [add_user()[4] for _ in range(PARALLEL_RACERS)]
    responses = _send_parallel(
        lambda idx: requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": "SharedTarget"},
            headers=auth_headers(tokens[idx]),
            timeout=CONCURRENCY_TIMEOUT_S,
        )
    )
    winners = [r for r in responses if r.status_code == 204]
    losers = [r for r in responses if r.status_code != 204]
    assert len(winners) == 1
    assert len(losers) == PARALLEL_RACERS - 1
    for loser in losers:
        assert_error(
            loser, "conflict", "User with nickname SharedTarget already exists"
        )

    users_rows = read_all_rows()["users"]
    assert [row.nickname for row in users_rows].count("SharedTarget") == 1


@pytest.mark.parametrize("first_op", ["register", "patch"])
def test_users_post_vs_patch_same_nickname_ordered_race(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    first_op: str,
) -> None:
    """REQ-USR-001 / REQ-USR-012 / AC-07: детерминированная гонка `POST /users`
    vs `PATCH /users/me` за один и тот же свободный `nickname` проходит без
    дедлоков 1213 и 500, победитель получает 201/204, проигравший — точный 409.
    """
    access_token = add_user()[4]
    target_nick = "RaceNick"

    def _register() -> requests.Response:
        return _register_user("new_racer", target_nick, "new_racer@test.test")

    def _patch() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": target_nick},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_TIMEOUT_S,
        )

    if first_op == "register":
        first_resp, second_resp = _run_ordered_race(
            db_engine,
            "INSERT",
            "users",
            _register,
            _patch,
            timing="AFTER",
            second_info_pattern="%UPDATE users%",
        )
        assert first_resp.status_code == 201
        assert_error(
            second_resp, "conflict", f"User with nickname {target_nick} already exists"
        )
    else:
        first_resp, second_resp = _run_ordered_race(
            db_engine,
            "UPDATE",
            "users",
            _patch,
            _register,
            timing="AFTER",
            second_info_pattern="%INSERT INTO users%",
        )
        assert first_resp.status_code == 204
        assert_error(
            second_resp, "conflict", f"User with nickname {target_nick} already exists"
        )

    all_rows = read_all_rows()
    assert [row.nickname for row in all_rows["users"]].count(target_nick) == 1
    assert [row.nickname for row in all_rows["user_nicknames"]].count(target_nick) == 1


def test_users_post_vs_patch_releasing_old_nickname_race(
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
) -> None:
    """REQ-USR-012 / AC-07: даже в момент, когда владелец `Alpha` меняет свой ник
    на `Beta`, параллельный `POST /users` не может перехватить `Alpha` (409).
    """
    assert_ok(_register_user("alice", "Alpha", "alice@test.test"), 201)
    alice_token = _login_user("alice")

    gate_name = "dtf_release_nick_gate"
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TRIGGER gate_after_update_users "
                "AFTER UPDATE ON users FOR EACH ROW "
                f"DO IF(GET_LOCK('{gate_name}', 15), RELEASE_LOCK('{gate_name}'), 0)"
            )
        )

    alice_responses: list[requests.Response] = []
    alice_errors: list[Exception] = []

    def _alice_changes() -> None:
        try:
            alice_responses.append(
                requests.patch(
                    LOCALHOST + "/users/me",
                    json={"nickname": "Beta"},
                    headers=auth_headers(alice_token),
                    timeout=CONCURRENCY_TIMEOUT_S,
                )
            )
        except requests.RequestException as exc:
            alice_errors.append(exc)

    alice_thread = threading.Thread(target=_alice_changes)
    started = False
    try:
        with db_engine.connect() as gate_conn:
            assert (
                gate_conn.execute(text(f"SELECT GET_LOCK('{gate_name}', 10)")).scalar()
                == 1
            )
            try:
                alice_thread.start()
                started = True
                entered = _wait_for_processlist(
                    db_engine,
                    state="User lock",
                    info_pattern=f"%{gate_name}%",
                    timeout_s=10.0,
                    stop_when=lambda: not alice_thread.is_alive(),
                )
                assert entered, "Alice finished before reaching AFTER UPDATE gate"
                # Пока транзакция alice держит UPDATE users (Alpha -> Beta),
                # bob пытается перехватить Alpha через POST /users и сразу получает 409.
                bob_resp = _register_user("bob", "Alpha", "bob@test.test")
            finally:
                gate_conn.execute(text(f"SELECT RELEASE_LOCK('{gate_name}')"))
    finally:
        # Дожидаемся завершения потока alice до DROP TRIGGER, чтобы транзакция
        # отпустила метаданные таблицы `users`, и гарантированно удаляем триггер.
        if started:
            alice_thread.join(timeout=CONCURRENCY_TIMEOUT_S + 5)
        with db_engine.begin() as conn:
            conn.execute(text("DROP TRIGGER IF EXISTS gate_after_update_users"))

    assert not alice_errors
    assert len(alice_responses) == 1
    assert alice_responses[0].status_code == 204
    assert_error(bob_resp, "conflict", "User with nickname Alpha already exists")

    all_rows = read_all_rows()
    assert [(row.username, row.nickname) for row in all_rows["users"]] == [
        ("alice", "Beta")
    ]
    assert sorted(
        (row.nickname, row.username) for row in all_rows["user_nicknames"]
    ) == [("Alpha", "alice"), ("Beta", "alice")]
