"""
Этот файл служит для хранения e2e-тестов конкурентности контура Auth и безопасности
аккаунта: уникальность регистрации/почты, ротация refresh-токена и сериализация
входа/обновления токенов с отзывом сессий и удалением аккаунта (см.
decisions/0009-api-atomicity.md и decisions/0019-accepted-risks-and-open-backlog.md).
"""

import contextlib
import hashlib
import threading
import time
from collections.abc import Callable

import pytest
import requests
from sqlalchemy import Engine, text

from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    assert_error,
    auth_headers,
    AddUserFixture,
    ReadAllRowsFixture,
)

PARALLEL_REQUESTS = 8
# Увеличенный таймаут для конкурентных e2e-тестов под нагрузкой Docker/MySQL:
# несколько потоков ждут снятия строковых блокировок и выполнения триггеров.
CONCURRENCY_REQUEST_TIMEOUT_S = max(REQUEST_TIMEOUT_S, 30)


def _send_together(
    send: Callable[[int], requests.Response],
    count: int = PARALLEL_REQUESTS,
    *,
    join_timeout_s: float = CONCURRENCY_REQUEST_TIMEOUT_S + 5,
) -> list[int]:
    """Отправляет запросы одновременно: барьер отпускает все потоки разом.

    Возвращает HTTP-коды в порядке индексов операций `0..count-1` независимо от
    порядка завершения потоков, чтобы разнородные группы сверяли ответ именно со
    своей операцией. Для однородных гонок вызывающий тест проверяет результат
    через `_assert_single_winner`.

    Args:
        send: функция (номер запроса) -> ответ сервера.
        count: сколько запросов отправить.
        join_timeout_s: общий бюджет времени ожидания завершения всех потоков.

    Returns:
        Список HTTP-кодов ответов в порядке индексов `0..count-1`.
    """
    barrier = threading.Barrier(count)
    codes: list[int | None] = [None] * count
    errors: list[Exception] = []

    def _worker(index: int) -> None:
        try:
            barrier.wait()
            codes[index] = send(index).status_code
        except (requests.RequestException, threading.BrokenBarrierError) as exc:
            errors.append(exc)
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.abort()

    threads = [
        threading.Thread(target=_worker, args=(index,)) for index in range(count)
    ]
    for thread in threads:
        thread.start()
    join_deadline = time.monotonic() + join_timeout_s
    for thread in threads:
        remaining = max(0.0, join_deadline - time.monotonic())
        thread.join(timeout=remaining)
    if errors:
        raise errors[0]
    assert all(not thread.is_alive() for thread in threads)
    assert all(code is not None for code in codes)
    return [code for code in codes if code is not None]


def _assert_single_winner(
    codes: list[int], success_code: int, conflict_code: int = 409
) -> None:
    """Проверяет исход однородной гонки без фиксации конкретного победителя.

    Ровно один запрос должен завершиться с `success_code`, все остальные —
    с `conflict_code`.

    Args:
        codes: список HTTP-кодов ответов в порядке индексов запросов.
        success_code: ожидаемый код единственного победителя (например, 201 или 204).
        conflict_code: ожидаемый код остальных запросов (по умолчанию 409).
    """
    assert len(codes) >= 1
    assert sorted(codes) == sorted([success_code] + [conflict_code] * (len(codes) - 1))


def test_users_post_same_username() -> None:
    def _register(_: int) -> requests.Response:
        return requests.post(
            LOCALHOST + "/users",
            json={
                "username": "racer",
                "nickname": "racer",
                "password": "tester_password",
                "email": "racer@test.test",
            },
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что регистрацию выигрывает один запрос, а остальные получают конфликт
    _assert_single_winner(_send_together(_register), 201)


def test_users_me_email_put_same_email(
    add_user: AddUserFixture, read_all_rows: ReadAllRowsFixture
) -> None:
    users = [add_user() for _ in range(PARALLEL_REQUESTS)]

    def _change_email(index: int) -> requests.Response:
        _, password, _, _, access_token, _ = users[index]
        return requests.put(
            LOCALHOST + "/users/me/email",
            json={"password": password, "email": "racer@test.test"},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что email достаётся одному пользователю, а остальные получают конфликт
    _assert_single_winner(_send_together(_change_email), 204)

    emails = [row.email for row in read_all_rows()["users"]]
    assert emails.count("racer@test.test") == 1


def _send_revocation(
    revocation: str, access_token: str, password: str
) -> requests.Response:
    """Отправляет один из запросов отзыва всех сессий пользователя.

    Args:
        revocation: вид отзыва ("delete_user", "change_password", "logout_all").
        access_token: действующий access token пользователя.
        password: текущий пароль пользователя.

    Returns:
        Ответ сервера на запрос отзыва.
    """
    headers = auth_headers(access_token)
    if revocation == "delete_user":
        return requests.delete(
            LOCALHOST + "/users/me",
            json={"password": password},
            headers=headers,
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )
    if revocation == "change_password":
        return requests.put(
            LOCALHOST + "/users/me/password",
            json={
                "previous_password": password,
                "new_password": "new_password_123",
            },
            headers=headers,
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )
    return requests.post(
        LOCALHOST + "/auth/logout-all",
        headers=headers,
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )


def _wait_for_processlist(
    db_engine: Engine,
    *,
    info_pattern: str,
    state: str | None = None,
    command: str | None = None,
    timeout_s: float = 10.0,
    stop_when: Callable[[], bool] | None = None,
) -> bool:
    """Ждёт появления нужного состояния соединения в MySQL processlist.

    Args:
        db_engine: engine тестовой БД.
        info_pattern: LIKE-шаблон для поля `INFO` в `information_schema.processlist`.
        state: ожидаемое значение `STATE` (если задано).
        command: ожидаемое значение `COMMAND` (если задано).
        timeout_s: максимальное время ожидания в секундах.
        stop_when: необязательный предикат раннего выхода (если поток уже завершился).

    Returns:
        `True`, если состояние в MySQL зафиксировано;
        `False`, если сработал `stop_when`.
    """
    deadline = time.monotonic() + timeout_s
    query = text(
        "SELECT COUNT(*) FROM information_schema.processlist "
        "WHERE ID != CONNECTION_ID() "
        "AND (:state IS NULL OR STATE = :state) "
        "AND (:command IS NULL OR COMMAND = :command) "
        "AND INFO LIKE :info_pattern"
    )
    params = {"state": state, "command": command, "info_pattern": info_pattern}
    while time.monotonic() < deadline:
        with db_engine.connect() as conn:
            if (conn.execute(query, params).scalar() or 0) > 0:
                return True
        if stop_when is not None and stop_when():
            return False
        time.sleep(0.01)
    pytest.fail(f"Timed out waiting for MySQL state: {params}")


def _run_ordered_race(
    db_engine: Engine,
    operation: str,
    table: str,
    first_fn: Callable[[], requests.Response],
    second_fn: Callable[[], requests.Response],
    *,
    timing: str = "BEFORE",
    second_info_pattern: str = "%FOR UPDATE%",
    wait_timeout_s: float = 10.0,
    join_timeout_s: float = CONCURRENCY_REQUEST_TIMEOUT_S + 5,
) -> tuple[requests.Response, requests.Response]:
    """Запускает два запроса в детерминированном порядке через MySQL GET_LOCK.

    Первый запрос входит в триггер записи на `table` и ждёт освобождения замка;
    после этого запускается второй запрос и ожидается его вход в `FOR UPDATE`
    (или иной ожидаемый SQL-запрос из `second_info_pattern`), и лишь затем
    первый запрос отпускается до `COMMIT`.

    Args:
        db_engine: engine тестовой БД.
        operation: операция триггера ("INSERT", "UPDATE" или "DELETE").
        table: имя таблицы для триггера.
        first_fn: функция первого HTTP-запроса.
        second_fn: функция второго HTTP-запроса.
        timing: момент срабатывания триггера ("BEFORE" или "AFTER").
        second_info_pattern: LIKE-шаблон SQL второго запроса, ожидающего блокировку.
        wait_timeout_s: таймаут ожидания нужного состояния в MySQL processlist.
        join_timeout_s: общий бюджет времени на завершение всех запущенных потоков.

    Returns:
        Кортеж ответов `(first_response, second_response)`.
    """
    gate_name = "dtf_concurrency_gate"
    with db_engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TRIGGER gate_{operation}_{table} "
                f"{timing} {operation} ON {table} FOR EACH ROW "
                f"DO IF(GET_LOCK('{gate_name}', 15), RELEASE_LOCK('{gate_name}'), 0)"
            )
        )
    results: dict[str, requests.Response] = {}
    errors: list[Exception] = []

    def _run(key: str, fn: Callable[[], requests.Response]) -> None:
        try:
            results[key] = fn()
        except requests.RequestException as exc:
            errors.append(exc)

    first_thread = threading.Thread(
        target=_run, args=("first", first_fn), name="race-first"
    )
    second_thread = threading.Thread(
        target=_run, args=("second", second_fn), name="race-second"
    )
    started_threads: list[threading.Thread] = []
    primary_exc: BaseException | None = None
    alive_threads: list[str] = []
    try:
        with db_engine.connect() as gate_conn:
            acquired = gate_conn.execute(
                text(f"SELECT GET_LOCK('{gate_name}', 10)")
            ).scalar()
            assert acquired == 1
            try:
                first_thread.start()
                started_threads.append(first_thread)
                entered_gate = _wait_for_processlist(
                    db_engine,
                    state="User lock",
                    info_pattern=f"%{gate_name}%",
                    timeout_s=wait_timeout_s,
                    stop_when=lambda: not first_thread.is_alive(),
                )
                if not entered_gate:
                    pytest.fail(
                        "First request finished before reaching MySQL write gate"
                    )
                second_thread.start()
                started_threads.append(second_thread)
                second_waiting = _wait_for_processlist(
                    db_engine,
                    command="Query",
                    info_pattern=second_info_pattern,
                    timeout_s=wait_timeout_s,
                    stop_when=lambda: not second_thread.is_alive(),
                )
                if not second_waiting:
                    pytest.fail(
                        "Second request finished before waiting on MySQL lock "
                        f"({second_info_pattern})"
                    )
            finally:
                gate_conn.execute(text(f"SELECT RELEASE_LOCK('{gate_name}')"))
    except BaseException as exc:
        primary_exc = exc
        raise
    finally:
        # Дожидаемся только реально запущенных потоков строго после RELEASE_LOCK
        # с общим ограниченным бюджетом времени, чтобы до teardown фикстуры server
        # не оставалось активных запросов.
        join_deadline = time.monotonic() + join_timeout_s
        for thread in started_threads:
            remaining = max(0.0, join_deadline - time.monotonic())
            thread.join(timeout=remaining)
        alive_threads = [thread.name for thread in started_threads if thread.is_alive()]
        if alive_threads and primary_exc is not None:
            # Не подменяем исходный сбой (например, pytest.fail из ожидания),
            # но фиксируем зависшие потоки в диагностике исключения.
            primary_exc.add_note(
                f"Race worker threads still alive after {join_timeout_s}s join "
                f"timeout: {alive_threads}"
            )

    if errors:
        raise errors[0]
    assert not alive_threads, f"Race worker threads still alive: {alive_threads}"
    return results["first"], results["second"]


def test_auth_refresh_same_token(
    add_user: AddUserFixture, db_engine: Engine, read_all_rows: ReadAllRowsFixture
) -> None:
    _, _, _, _, _, refresh_token = add_user()

    def _refresh() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    first_resp, second_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _refresh, _refresh
    )

    assert first_resp.status_code == 200
    assert_error(second_resp, "invalid-token", "Missing or invalid token")
    new_refresh_token = first_resp.json()["refresh_token"]
    assert new_refresh_token != refresh_token
    tokens = read_all_rows()["refresh_tokens"]
    assert len(tokens) == 1
    # В БД хранятся SHA-256 хеши токенов (см. decisions/0012-account-security.md):
    # сравниваем с хешами старого и нового токенов, а не с сырыми строками.
    assert tokens[0].token != hashlib.sha256(refresh_token.encode()).hexdigest()
    assert tokens[0].token == hashlib.sha256(new_refresh_token.encode()).hexdigest()


@pytest.mark.parametrize("revocation", ["delete_user", "change_password", "logout_all"])
def test_auth_refresh_vs_revocation(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    revocation: str,
) -> None:
    _, password, _, _, access_token, refresh_token = add_user()

    def _refresh() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _revoke() -> requests.Response:
        return _send_revocation(revocation, access_token, password)

    refresh_resp, revoke_resp = _run_ordered_race(
        db_engine, "INSERT", "access_tokens", _refresh, _revoke
    )

    assert revoke_resp.status_code == 204
    assert refresh_resp.status_code == 200
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


@pytest.mark.parametrize("login_by", ["username", "email"])
@pytest.mark.parametrize("revocation", ["delete_user", "change_password", "logout_all"])
def test_auth_login_vs_revocation(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    login_by: str,
    revocation: str,
) -> None:
    username, password, _, email, access_token, _ = add_user()
    identifier = username if login_by == "username" else email

    def _login() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/login",
            json={login_by: identifier, "password": password},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _revoke() -> requests.Response:
        return _send_revocation(revocation, access_token, password)

    login_resp, revoke_resp = _run_ordered_race(
        db_engine, "INSERT", "access_tokens", _login, _revoke
    )

    assert revoke_resp.status_code == 204
    assert login_resp.status_code == 200
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


def test_auth_operations_different_users(add_user: AddUserFixture) -> None:
    users = [add_user() for _ in range(PARALLEL_REQUESTS)]

    def _operate(index: int) -> requests.Response:
        username, password, _, _, access_token, refresh_token = users[index]
        op = index % 5
        if op == 0:
            return requests.post(
                LOCALHOST + "/auth/login",
                json={"username": username, "password": password},
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        if op == 1:
            return requests.post(
                LOCALHOST + "/auth/refresh",
                json={"refresh_token": refresh_token},
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        if op == 2:
            return _send_revocation("logout_all", access_token, password)
        if op == 3:
            return _send_revocation("change_password", access_token, password)
        return _send_revocation("delete_user", access_token, password)

    # Каждый индекс операции сверяется со своим ожидаемым кодом без сортировки:
    # 0=login(200), 1=refresh(200), 2=logout_all(204), 3=change_password(204),
    # 4=delete_user(204).
    expected = [200 if i % 5 in (0, 1) else 204 for i in range(PARALLEL_REQUESTS)]
    assert _send_together(_operate) == expected


@pytest.mark.parametrize("revocation", ["delete_user", "change_password", "logout_all"])
def test_revocation_blocks_auth_refresh(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    revocation: str,
) -> None:
    _, password, _, _, access_token, refresh_token = add_user()

    def _revoke() -> requests.Response:
        return _send_revocation(revocation, access_token, password)

    def _refresh() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    revoke_resp, refresh_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _revoke, _refresh
    )

    assert revoke_resp.status_code == 204
    assert_error(refresh_resp, "invalid-token", "Missing or invalid token")
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


@pytest.mark.parametrize("login_by", ["username", "email"])
@pytest.mark.parametrize("revocation", ["delete_user", "change_password"])
def test_revocation_blocks_auth_login(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    login_by: str,
    revocation: str,
) -> None:
    username, password, _, email, access_token, _ = add_user()
    identifier = username if login_by == "username" else email

    def _revoke() -> requests.Response:
        return _send_revocation(revocation, access_token, password)

    def _login() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/login",
            json={login_by: identifier, "password": password},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    revoke_resp, login_resp = _run_ordered_race(
        db_engine,
        "DELETE",
        "refresh_tokens",
        _revoke,
        _login,
        second_info_pattern="%FOR SHARE%",
    )

    assert revoke_resp.status_code == 204
    assert_error(login_resp, "invalid-credentials", "Incorrect login or password")
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


def test_auth_login_by_email_vs_change_email(
    add_user: AddUserFixture, db_engine: Engine
) -> None:
    _, password, _, email, access_token, _ = add_user()

    def _change_email() -> requests.Response:
        return requests.put(
            LOCALHOST + "/users/me/email",
            json={"password": password, "email": "new_email@test.test"},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _login() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/login",
            json={"email": email, "password": password},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    put_resp, login_resp = _run_ordered_race(
        db_engine,
        "UPDATE",
        "users",
        _change_email,
        _login,
        second_info_pattern="%FOR SHARE%",
    )

    assert put_resp.status_code == 204
    assert_error(login_resp, "invalid-credentials", "Incorrect login or password")


def test_logout_all_blocks_delete_user(
    add_user: AddUserFixture, db_engine: Engine, read_all_rows: ReadAllRowsFixture
) -> None:
    _, password, _, _, access_token, _ = add_user()

    def _logout_all() -> requests.Response:
        return _send_revocation("logout_all", access_token, password)

    def _delete_user() -> requests.Response:
        return _send_revocation("delete_user", access_token, password)

    logout_resp, delete_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _logout_all, _delete_user
    )

    assert logout_resp.status_code == 204
    assert_error(delete_resp, "invalid-token", "Missing or invalid token")
    users = read_all_rows()["users"]
    assert len(users) == 1
    assert users[0].is_deleted is False


def test_logout_all_blocks_change_email(
    add_user: AddUserFixture, db_engine: Engine, read_all_rows: ReadAllRowsFixture
) -> None:
    _, password, _, initial_email, access_token, _ = add_user()

    def _logout_all() -> requests.Response:
        return _send_revocation("logout_all", access_token, password)

    def _change_email() -> requests.Response:
        return requests.put(
            LOCALHOST + "/users/me/email",
            json={"password": password, "email": "new@test.test"},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    logout_resp, change_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _logout_all, _change_email
    )

    assert logout_resp.status_code == 204
    assert_error(change_resp, "invalid-token", "Missing or invalid token")
    users = read_all_rows()["users"]
    assert len(users) == 1
    assert users[0].email == initial_email


def test_users_post_same_email_different_usernames(
    read_all_rows: ReadAllRowsFixture,
) -> None:
    def _register(index: int) -> requests.Response:
        return requests.post(
            LOCALHOST + "/users",
            json={
                "username": f"racer_{index}",
                "nickname": f"racer_{index}",
                "password": "tester_password",
                "email": "racer@test.test",
            },
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что при параллельной регистрации с разными username и одинаковым email
    # побеждает ровно один запрос, а остальные получают 409 Conflict.
    _assert_single_winner(_send_together(_register), 201)
    emails = [row.email for row in read_all_rows()["users"]]
    assert emails.count("racer@test.test") == 1


def test_auth_logout_blocks_refresh(
    add_user: AddUserFixture, db_engine: Engine, read_all_rows: ReadAllRowsFixture
) -> None:
    _, _, _, _, access_token, refresh_token = add_user()

    def _logout() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/logout",
            json={"refresh_token": refresh_token},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _refresh() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    logout_resp, refresh_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _logout, _refresh
    )

    assert logout_resp.status_code == 204
    assert_error(refresh_resp, "invalid-token", "Missing or invalid token")
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


def test_auth_refresh_vs_logout(
    add_user: AddUserFixture, db_engine: Engine, read_all_rows: ReadAllRowsFixture
) -> None:
    _, _, _, _, access_token, refresh_token = add_user()

    def _refresh() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _logout() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/logout",
            json={"refresh_token": refresh_token},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    refresh_resp, logout_resp = _run_ordered_race(
        db_engine, "INSERT", "access_tokens", _refresh, _logout
    )

    assert refresh_resp.status_code == 200
    assert logout_resp.status_code == 204
    new_tokens = refresh_resp.json()
    rows = read_all_rows()
    assert [row.token for row in rows["access_tokens"]] == [
        hashlib.sha256(new_tokens["access_token"].encode()).hexdigest()
    ]
    assert [row.token for row in rows["refresh_tokens"]] == [
        hashlib.sha256(new_tokens["refresh_token"].encode()).hexdigest()
    ]
    assert new_tokens["access_token"] != access_token
    assert new_tokens["refresh_token"] != refresh_token


@pytest.mark.parametrize("revocation", ["logout_all", "delete_user"])
def test_revocation_blocks_change_password(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    revocation: str,
) -> None:
    username, password, _, _, access_token, _ = add_user()

    def _revoke() -> requests.Response:
        return _send_revocation(revocation, access_token, password)

    def _change_password() -> requests.Response:
        return _send_revocation("change_password", access_token, password)

    revoke_resp, change_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _revoke, _change_password
    )

    assert revoke_resp.status_code == 204
    assert_error(change_resp, "invalid-token", "Missing or invalid token")
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []
    if revocation == "logout_all":
        login_resp = requests.post(
            LOCALHOST + "/auth/login",
            json={"username": username, "password": password},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )
        assert login_resp.status_code == 200
    else:
        users = rows["users"]
        assert len(users) == 1
        assert users[0].is_deleted is True


@pytest.mark.parametrize(
    "operation", ["delete_user", "change_password", "change_email"]
)
def test_auth_logout_blocks_account_mutation(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    operation: str,
) -> None:
    username, password, _, initial_email, access_token, refresh_token = add_user()

    def _logout() -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/logout",
            json={"refresh_token": refresh_token},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _mutate() -> requests.Response:
        if operation == "change_email":
            return requests.put(
                LOCALHOST + "/users/me/email",
                json={"password": password, "email": "new@test.test"},
                headers=auth_headers(access_token),
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        return _send_revocation(operation, access_token, password)

    logout_resp, mutate_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _logout, _mutate
    )

    assert logout_resp.status_code == 204
    assert_error(mutate_resp, "invalid-token", "Missing or invalid token")
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []
    users = rows["users"]
    assert len(users) == 1
    assert users[0].is_deleted is False
    assert users[0].email == initial_email
    if operation == "change_password":
        login_resp = requests.post(
            LOCALHOST + "/auth/login",
            json={"username": username, "password": password},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )
        assert login_resp.status_code == 200


@pytest.mark.parametrize("first_op", ["register", "change_email"])
def test_users_post_vs_change_email_same_email(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    first_op: str,
) -> None:
    _, password, _, initial_email, access_token, _ = add_user()
    target_email = "racer@test.test"

    def _register() -> requests.Response:
        return requests.post(
            LOCALHOST + "/users",
            json={
                "username": "racer_new",
                "nickname": "racer_new",
                "password": "tester_password",
                "email": target_email,
            },
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _change_email() -> requests.Response:
        return requests.put(
            LOCALHOST + "/users/me/email",
            json={"password": password, "email": target_email},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Используем AFTER-триггер, чтобы первая транзакция уже взяла блокировку на
    # уникальном индексе email, а вторая гарантированно упёрлась в неё в MySQL.
    if first_op == "register":
        first_resp, second_resp = _run_ordered_race(
            db_engine,
            "INSERT",
            "users",
            _register,
            _change_email,
            timing="AFTER",
            second_info_pattern="%UPDATE users%",
        )
        assert first_resp.status_code == 201
        assert_error(
            second_resp, "conflict", f"User with email {target_email} already exists"
        )
    else:
        first_resp, second_resp = _run_ordered_race(
            db_engine,
            "UPDATE",
            "users",
            _change_email,
            _register,
            timing="AFTER",
            second_info_pattern="%INSERT INTO users%",
        )
        assert first_resp.status_code == 204
        # Гонка доходит до IntegrityError на INSERT (см. db/user.py::add_user),
        # и по явному имени ключа uq_users_email возвращается точное поле.
        assert_error(
            second_resp, "conflict", f"User with email {target_email} already exists"
        )

    users = read_all_rows()["users"]
    emails = [row.email for row in users]
    assert emails.count(target_email) == 1
    if first_op == "register":
        assert initial_email in emails


def _send_profile_revocation(
    revocation: str, access_token: str, refresh_token: str, password: str
) -> requests.Response:
    """Отправляет одну из операций отзыва токенов (включая одиночный logout).

    Args:
        revocation: вид отзыва ("logout", "logout_all", "change_password",
            "delete_user").
        access_token: действующий access token пользователя.
        refresh_token: действующий refresh token пользователя.
        password: текущий пароль пользователя.

    Returns:
        Ответ сервера на запрос отзыва.
    """
    if revocation == "logout":
        return requests.post(
            LOCALHOST + "/auth/logout",
            json={"refresh_token": refresh_token},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )
    return _send_revocation(revocation, access_token, password)


@pytest.mark.parametrize(
    "revocation", ["logout", "logout_all", "change_password", "delete_user"]
)
def test_revocation_blocks_profile_patch(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    revocation: str,
) -> None:
    _, password, initial_nickname, _, access_token, refresh_token = add_user()
    initial_user = read_all_rows()["users"][0]
    initial_description = initial_user.description
    initial_avatar = initial_user.avatar

    def _revoke() -> requests.Response:
        return _send_profile_revocation(
            revocation, access_token, refresh_token, password
        )

    def _patch() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={
                "nickname": "patched_nick",
                "description": "patched_desc",
                "avatar": "https://patched.test/avatar.png",
            },
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    revoke_resp, patch_resp = _run_ordered_race(
        db_engine, "DELETE", "refresh_tokens", _revoke, _patch
    )

    assert revoke_resp.status_code == 204
    assert_error(patch_resp, "invalid-token", "Missing or invalid token")

    repeat_resp = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )
    assert_error(repeat_resp, "invalid-token", "Missing or invalid token")

    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []
    assert rows["user_name_history"] == []
    users = rows["users"]
    assert len(users) == 1
    assert users[0].nickname == initial_nickname
    assert users[0].description == initial_description
    assert users[0].avatar == initial_avatar
    assert users[0].is_deleted is (revocation == "delete_user")


@pytest.mark.parametrize(
    "revocation", ["logout", "logout_all", "change_password", "delete_user"]
)
def test_profile_patch_before_revocation(
    add_user: AddUserFixture,
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    revocation: str,
) -> None:
    username, password, initial_nickname, _, access_token, refresh_token = add_user()

    def _patch() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={
                "nickname": "patched_nick",
                "description": "patched_desc",
            },
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _revoke() -> requests.Response:
        return _send_profile_revocation(
            revocation, access_token, refresh_token, password
        )

    patch_resp, revoke_resp = _run_ordered_race(
        db_engine, "UPDATE", "users", _patch, _revoke
    )

    assert patch_resp.status_code == 204
    assert revoke_resp.status_code == 204

    repeat_resp = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": "nickname"},
        headers=auth_headers(access_token),
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )
    assert_error(repeat_resp, "invalid-token", "Missing or invalid token")

    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []
    assert [(row.username, row.old_name) for row in rows["user_name_history"]] == [
        (username, initial_nickname)
    ]
    users = rows["users"]
    assert len(users) == 1
    assert users[0].nickname == "patched_nick"
    assert users[0].description == "patched_desc"
    assert users[0].is_deleted is (revocation == "delete_user")


@pytest.mark.parametrize(
    ("first_nick", "second_nick"),
    [("Bravo", "Charlie"), ("Charlie", "Bravo")],
)
def test_profile_patch_concurrent_nickname_history(
    db_engine: Engine,
    read_all_rows: ReadAllRowsFixture,
    first_nick: str,
    second_nick: str,
) -> None:
    reg_resp = requests.post(
        LOCALHOST + "/users",
        json={
            "username": "nick_racer",
            "nickname": "Alpha",
            "password": "tester_password",
            "email": "nick_racer@test.test",
        },
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )
    assert reg_resp.status_code == 201
    login_resp = requests.post(
        LOCALHOST + "/auth/login",
        json={"username": "nick_racer", "password": "tester_password"},
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )
    assert login_resp.status_code == 200
    access_token = login_resp.json()["access_token"]

    def _patch_first() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": first_nick},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _patch_second() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={"nickname": second_nick},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    first_resp, second_resp = _run_ordered_race(
        db_engine, "UPDATE", "users", _patch_first, _patch_second
    )

    # Первый запрос меняет ник и запускает 7-дневный таймер, второй ждёт FOR UPDATE,
    # видит активный таймер под READ COMMITTED и получает 429 (REQ-USR-003).
    assert first_resp.status_code == 204
    assert_error(
        second_resp,
        "too-many-requests",
        "Nickname can only be changed once every 7 days",
    )
    assert int(second_resp.headers["Retry-After"]) >= 1

    rows = read_all_rows()
    assert len(rows["users"]) == 1
    assert rows["users"][0].nickname == first_nick
    assert sorted(row.old_name for row in rows["user_name_history"]) == ["Alpha"]

    # Повторная отправка текущего имени не блокируется таймером и не создаёт
    # лишней записи в истории.
    repeat_resp = requests.patch(
        LOCALHOST + "/users/me",
        json={"nickname": first_nick},
        headers=auth_headers(access_token),
        timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
    )
    assert repeat_resp.status_code == 204
    rows_after_repeat = read_all_rows()
    assert rows_after_repeat["users"][0].nickname == first_nick
    assert sorted(row.old_name for row in rows_after_repeat["user_name_history"]) == [
        "Alpha"
    ]


def test_run_ordered_race_joins_first_worker_on_wait_failure(
    db_engine: Engine,
) -> None:
    """Проверяет, что при отказе ожидания первого запроса блокировка снята,
    первый поток завершён до teardown, второй не запускался, а причина отказа сохранена.
    """
    worker_threads: list[threading.Thread] = []
    first_finished = threading.Event()
    second_started = threading.Event()

    def _first() -> requests.Response:
        worker_threads.append(threading.current_thread())
        try:
            # Ждём реального снятия MySQL-замка помощником гонки, не входя в триггер,
            # чтобы спровоцировать отказ ожидания первого запроса при живом потоке.
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                with db_engine.connect() as conn:
                    if (
                        conn.execute(
                            text("SELECT IS_FREE_LOCK('dtf_concurrency_gate')")
                        ).scalar()
                        == 1
                    ):
                        break
                time.sleep(0.01)
            return requests.get(
                LOCALHOST + "/health",
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        finally:
            first_finished.set()

    def _second() -> requests.Response:
        second_started.set()
        return requests.get(
            LOCALHOST + "/health",
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    with pytest.raises(pytest.fail.Exception) as exc_info:
        _run_ordered_race(
            db_engine,
            "DELETE",
            "refresh_tokens",
            _first,
            _second,
            wait_timeout_s=0.3,
        )

    with db_engine.connect() as conn:
        lock_is_free = conn.execute(
            text("SELECT IS_FREE_LOCK('dtf_concurrency_gate')")
        ).scalar()
    assert lock_is_free == 1
    assert "Timed out waiting for MySQL state" in str(exc_info.value)
    assert not second_started.is_set()
    assert len(worker_threads) == 1
    assert first_finished.is_set()
    assert not worker_threads[0].is_alive()


def test_run_ordered_race_joins_both_workers_on_second_wait_failure(
    add_user: AddUserFixture, db_engine: Engine
) -> None:
    """Проверяет, что при отказе ожидания второго запроса блокировка снята,
    оба запущенных потока завершены до teardown, а причина отказа сохранена.
    """
    _, _, _, _, _, refresh_token = add_user()
    worker_threads: list[threading.Thread] = []
    first_finished = threading.Event()
    second_finished = threading.Event()

    def _first() -> requests.Response:
        worker_threads.append(threading.current_thread())
        try:
            return requests.post(
                LOCALHOST + "/auth/refresh",
                json={"refresh_token": refresh_token},
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        finally:
            first_finished.set()

    def _second() -> requests.Response:
        worker_threads.append(threading.current_thread())
        try:
            return requests.get(
                LOCALHOST + "/health",
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            )
        finally:
            second_finished.set()

    with pytest.raises(pytest.fail.Exception) as exc_info:
        _run_ordered_race(db_engine, "DELETE", "refresh_tokens", _first, _second)

    with db_engine.connect() as conn:
        lock_is_free = conn.execute(
            text("SELECT IS_FREE_LOCK('dtf_concurrency_gate')")
        ).scalar()
    assert lock_is_free == 1
    assert "Second request finished before waiting on MySQL lock" in str(exc_info.value)
    assert len(worker_threads) == 2
    assert first_finished.is_set()
    assert second_finished.is_set()
    assert all(not thread.is_alive() for thread in worker_threads)


def test_run_ordered_race_bounds_join_wait_and_preserves_failure(
    db_engine: Engine,
) -> None:
    """Проверяет, что join в аварийном пути ограничен по времени, не прячет
    исходную причину отказа и фиксирует незавершившийся поток в диагностике.
    """
    worker_threads: list[threading.Thread] = []
    release_worker = threading.Event()

    def _first() -> requests.Response:
        worker_threads.append(threading.current_thread())
        release_worker.wait(timeout=10.0)
        return requests.get(
            LOCALHOST + "/health",
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    def _second() -> requests.Response:
        return requests.get(
            LOCALHOST + "/health",
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    started_at = time.monotonic()
    try:
        with pytest.raises(pytest.fail.Exception) as exc_info:
            _run_ordered_race(
                db_engine,
                "DELETE",
                "refresh_tokens",
                _first,
                _second,
                wait_timeout_s=0.1,
                join_timeout_s=0.2,
            )
        elapsed = time.monotonic() - started_at

        with db_engine.connect() as conn:
            lock_is_free = conn.execute(
                text("SELECT IS_FREE_LOCK('dtf_concurrency_gate')")
            ).scalar()
        assert lock_is_free == 1
        assert elapsed < 2.0
        assert "Timed out waiting for MySQL state" in str(exc_info.value)
        notes = getattr(exc_info.value, "__notes__", [])
        assert any("race-first" in note for note in notes)
    finally:
        release_worker.set()
        for thread in worker_threads:
            thread.join(timeout=5.0)
        assert all(not thread.is_alive() for thread in worker_threads)


def _response_with_status(status_code: int) -> requests.Response:
    """Создаёт `requests.Response` с заданным HTTP-кодом для проверки помощника."""
    response = requests.Response()
    response.status_code = status_code
    return response


def test_send_together_preserves_operation_order_and_detects_swapped_codes() -> None:
    """Проверяет, что `_send_together` привязывает HTTP-код к индексу операции:
    перестановка `login=204` и `logout-all=200` обнаруживается, а правильные коды
    принимаются даже при обратном порядке завершения потоков.
    """
    expected = [200, 204]

    def _swapped(index: int) -> requests.Response:
        # Индекс 0 — login (ожидался 200), индекс 1 — logout-all (ожидался 204).
        return _response_with_status(204 if index == 0 else 200)

    swapped_codes = _send_together(_swapped, count=2)
    assert sorted(swapped_codes) == sorted(expected)
    assert swapped_codes == [204, 200]
    assert swapped_codes != expected

    logout_finished = threading.Event()

    def _reversed_completion(index: int) -> requests.Response:
        if index == 0:
            assert logout_finished.wait(timeout=5.0)
            return _response_with_status(200)
        resp = _response_with_status(204)
        logout_finished.set()
        return resp

    assert _send_together(_reversed_completion, count=2) == expected


def test_send_together_single_winner_allows_any_winner_and_rejects_extra_success() -> (
    None
):
    """Проверяет, что `_assert_single_winner` принимает любого победителя в
    однородной гонке, но отклоняет лишний успешный ответ или отсутствие победителя.
    """
    for winner_index in range(3):

        def _single_winner(index: int, target: int = winner_index) -> requests.Response:
            return _response_with_status(201 if index == target else 409)

        _assert_single_winner(_send_together(_single_winner, count=3), 201)

    def _two_winners(index: int) -> requests.Response:
        return _response_with_status(201 if index < 2 else 409)

    with pytest.raises(AssertionError):
        _assert_single_winner(_send_together(_two_winners, count=3), 201)

    def _no_winners(_: int) -> requests.Response:
        return _response_with_status(409)

    with pytest.raises(AssertionError):
        _assert_single_winner(_send_together(_no_winners, count=3), 201)


def test_send_together_propagates_request_exception() -> None:
    """Проверяет, что `_send_together` пробрасывает `requests.RequestException`
    из рабочего потока, не маскируя сетевой сбой.
    """

    def _failing(index: int) -> requests.Response:
        if index == 1:
            raise requests.ConnectionError("simulated transport failure")
        return _response_with_status(200)

    with pytest.raises(requests.ConnectionError, match="simulated transport failure"):
        _send_together(_failing, count=2)


def test_send_together_fails_on_join_timeout() -> None:
    """Проверяет, что `_send_together` падает при превышении `join_timeout_s`
    зависшим потоком и не ждёт бесконечно.
    """
    release_worker = threading.Event()
    worker_threads: list[threading.Thread] = []

    def _stalling(index: int) -> requests.Response:
        worker_threads.append(threading.current_thread())
        if index == 1:
            release_worker.wait(timeout=10.0)
        return _response_with_status(200)

    started_at = time.monotonic()
    try:
        with pytest.raises(AssertionError):
            _send_together(_stalling, count=2, join_timeout_s=0.1)
        elapsed = time.monotonic() - started_at
        assert elapsed < 2.0
    finally:
        release_worker.set()
        for thread in worker_threads:
            thread.join(timeout=5.0)
        assert all(not thread.is_alive() for thread in worker_threads)
