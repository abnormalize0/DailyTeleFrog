"""
Этот файл служит для хранения e2e-тестов одновременных одинаковых запросов: так выглядят
двойной клик и повтор при сетевом сбое. Проверка «нашли, что строки нет, и вставили»
не защищает от них: результат гарантирует первичный или уникальный ключ БД, а
взаимоисключающие строки в разных таблицах защищает блокировка. Клиент при этом не
должен получать 500 (см. decisions/0009-api-atomicity.md).
"""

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
    AddArticle,
    AddComment,
    AddUser,
    ReadAllRows,
    assert_ok,
    auth_headers,
    read_field,
)

PARALLEL_REQUESTS = 8
OPPOSITE_REACTION_ROUNDS = 5
# Увеличенный таймаут для конкурентных e2e-тестов под нагрузкой Docker/MySQL:
# несколько потоков ждут снятия строковых блокировок и выполнения триггеров.
CONCURRENCY_REQUEST_TIMEOUT_S = max(REQUEST_TIMEOUT_S, 30)


def _send_together(
    send: Callable[[int], requests.Response], count: int = PARALLEL_REQUESTS
) -> list[int]:
    """Отправляет запросы одновременно: барьер отпускает все потоки разом.

    Args:
        send: функция (номер запроса) -> ответ сервера.
        count: сколько запросов отправить.

    Returns:
        Отсортированный список HTTP-кодов ответов.
    """
    barrier = threading.Barrier(count)
    codes: list[int] = []
    errors: list[Exception] = []

    def _worker(index: int) -> None:
        try:
            barrier.wait()
            codes.append(send(index).status_code)
        except (requests.RequestException, threading.BrokenBarrierError) as exc:
            errors.append(exc)
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.abort()

    threads = [
        threading.Thread(target=_worker, args=(index,)) for index in range(count)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=CONCURRENCY_REQUEST_TIMEOUT_S + 5)
    if errors:
        raise errors[0]
    assert all(not thread.is_alive() for thread in threads)
    return sorted(codes)


def _run_barrier_requests(
    requests_by_key: dict[str, Callable[[], requests.Response]],
) -> dict[str, requests.Response]:
    """Запускает именованные запросы одновременно через Barrier с пробросом ошибок.

    Args:
        requests_by_key: словарь {ключ: функция отправки HTTP-запроса}.

    Returns:
        Словарь {ключ: ответ сервера}.
    """
    barrier = threading.Barrier(len(requests_by_key))
    results: dict[str, requests.Response] = {}
    errors: list[Exception] = []

    def _worker(key: str, fn: Callable[[], requests.Response]) -> None:
        try:
            barrier.wait()
            results[key] = fn()
        except (requests.RequestException, threading.BrokenBarrierError) as exc:
            errors.append(exc)
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.abort()

    threads = [
        threading.Thread(target=_worker, args=(key, fn))
        for key, fn in requests_by_key.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=CONCURRENCY_REQUEST_TIMEOUT_S + 5)
    if errors:
        raise errors[0]
    assert all(not thread.is_alive() for thread in threads)
    return results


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
    assert _send_together(_register) == [201] + [409] * (PARALLEL_REQUESTS - 1)


def test_users_me_email_put_same_email(
    add_user: AddUser, read_all_rows: ReadAllRows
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
    assert _send_together(_change_email) == [204] + [409] * (PARALLEL_REQUESTS - 1)

    emails = [row.email for row in read_all_rows()["users"]]
    assert emails.count("racer@test.test") == 1


def test_users_me_patch_same_subscription(add_user: AddUser) -> None:
    access_token = add_user()[4]

    def _subscribe(_: int) -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={"sub-tags": ["tag"]},
            headers=auth_headers(access_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что повтор PATCH не считается ошибкой и подписка остаётся одна
    assert _send_together(_subscribe) == [204] * PARALLEL_REQUESTS
    answer = read_field("/users/me", "sub_tags", access_token)
    assert answer == ["tag"]


@pytest.mark.parametrize("resource", ["articles", "comments"])
@pytest.mark.parametrize(
    "reaction, opposite, counter",
    [("like", "dislike", "likes"), ("dislike", "like", "dislikes")],
)
def test_reaction_put_same_user(
    add_user: AddUser,
    add_article: AddArticle,
    add_comment: AddComment,
    resource: str,
    reaction: str,
    opposite: str,
    counter: str,
) -> None:
    author_token = add_user()[4]
    reader_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    path = f"/{resource}/{article_id if resource == 'articles' else comment_id}"
    headers = auth_headers(reader_token)
    assert_ok(
        requests.put(
            f"{LOCALHOST}{path}/{opposite}", headers=headers, timeout=REQUEST_TIMEOUT_S
        ),
        204,
    )

    def _react(_: int) -> requests.Response:
        return requests.put(
            f"{LOCALHOST}{path}/{reaction}",
            headers=headers,
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что PUT идемпотентен и при одновременных повторах
    assert _send_together(_react) == [204] * PARALLEL_REQUESTS
    data_path = f"{path}/data" if resource == "articles" else path
    assert read_field(data_path, counter) == 1
    other_counter = "dislikes" if counter == "likes" else "likes"
    assert read_field(data_path, other_counter) == 0


@pytest.mark.parametrize("resource", ["articles", "comments"])
def test_opposite_reactions_same_user(
    add_user: AddUser,
    add_article: AddArticle,
    add_comment: AddComment,
    resource: str,
) -> None:
    author_token = add_user()[4]
    reader_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    path = f"/{resource}/{article_id if resource == 'articles' else comment_id}"

    headers = auth_headers(reader_token)
    data_path = f"{path}/data" if resource == "articles" else path

    def _react(index: int) -> requests.Response:
        reaction = "like" if index else "dislike"
        return requests.put(
            f"{LOCALHOST}{path}/{reaction}",
            headers=headers,
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что лайк и дизлайк одновременно оставляют одну реакцию. Запросов ровно
    # два и каждый раунд начинается без реакций: при большем числе запросов следующие
    # убирают лишнюю реакцию, и ошибка не видна в итоговом состоянии.
    for _ in range(OPPOSITE_REACTION_ROUNDS):
        assert_ok(
            requests.delete(
                f"{LOCALHOST}{path}/like", headers=headers, timeout=REQUEST_TIMEOUT_S
            ),
            204,
        )
        assert_ok(
            requests.delete(
                f"{LOCALHOST}{path}/dislike", headers=headers, timeout=REQUEST_TIMEOUT_S
            ),
            204,
        )
        assert _send_together(_react, count=2) == [204, 204]
        likes = read_field(data_path, "likes")
        dislikes = read_field(data_path, "dislikes")
        assert isinstance(likes, int) and isinstance(dislikes, int)
        assert likes + dislikes == 1


def test_opposite_reactions_different_users(
    add_user: AddUser, add_article: AddArticle
) -> None:
    article_id = add_article(add_user()[4])
    tokens = [add_user()[4] for _ in range(PARALLEL_REQUESTS)]

    def _react(index: int) -> requests.Response:
        reaction = "like" if index % 2 else "dislike"
        return requests.put(
            f"{LOCALHOST}/articles/{article_id}/{reaction}",
            headers=auth_headers(tokens[index]),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    # Проверка, что очередь реакций не мешает разным пользователям и не даёт
    # взаимоблокировок на одной статье
    assert _send_together(_react) == [204] * PARALLEL_REQUESTS
    assert read_field(f"/articles/{article_id}/data", "likes") == PARALLEL_REQUESTS // 2
    assert (
        read_field(f"/articles/{article_id}/data", "dislikes") == PARALLEL_REQUESTS // 2
    )


def _delay_write(db_engine: Engine, operation: str, table: str, seconds: float) -> None:
    """Создаёт MySQL-триггер, замедляющий запись в таблицу на заданное число секунд.

    Args:
        db_engine: engine тестовой БД.
        operation: операция ("INSERT", "UPDATE" или "DELETE").
        table: имя таблицы.
        seconds: задержка в секундах.

    Returns:
        None
    """
    with db_engine.begin() as connection:
        connection.execute(
            text(
                f"CREATE TRIGGER delay_{operation}_{table} "
                f"BEFORE {operation} ON {table} FOR EACH ROW "
                f"DO SLEEP({seconds})"
            )
        )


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
    second_info_pattern: str = "%FOR UPDATE%",
) -> tuple[requests.Response, requests.Response]:
    """Запускает два запроса в детерминированном порядке через MySQL GET_LOCK.

    Первый запрос входит в триггер записи на `table` и ждёт освобождения замка;
    после этого запускается второй запрос и ожидается его вход в `FOR UPDATE`,
    и лишь затем первый запрос отпускается до `COMMIT`.

    Args:
        db_engine: engine тестовой БД.
        operation: операция триггера ("INSERT", "UPDATE" или "DELETE").
        table: имя таблицы для триггера.
        first_fn: функция первого HTTP-запроса.
        second_fn: функция второго HTTP-запроса.
        second_info_pattern: LIKE-шаблон SQL второго запроса, ожидающего блокировку.

    Returns:
        Кортеж ответов `(first_response, second_response)`.
    """
    gate_name = "dtf_concurrency_gate"
    with db_engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TRIGGER gate_{operation}_{table} "
                f"BEFORE {operation} ON {table} FOR EACH ROW "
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

    first_thread = threading.Thread(target=_run, args=("first", first_fn))
    second_thread = threading.Thread(target=_run, args=("second", second_fn))
    with db_engine.connect() as gate_conn:
        acquired = gate_conn.execute(
            text(f"SELECT GET_LOCK('{gate_name}', 10)")
        ).scalar()
        assert acquired == 1
        try:
            first_thread.start()
            entered_gate = _wait_for_processlist(
                db_engine,
                state="User lock",
                info_pattern=f"%{gate_name}%",
                stop_when=lambda: not first_thread.is_alive(),
            )
            if not entered_gate:
                pytest.fail("First request finished before reaching MySQL write gate")
            second_thread.start()
            _wait_for_processlist(
                db_engine,
                command="Query",
                info_pattern=second_info_pattern,
                stop_when=lambda: not second_thread.is_alive(),
            )
        finally:
            gate_conn.execute(text(f"SELECT RELEASE_LOCK('{gate_name}')"))

    first_thread.join(timeout=CONCURRENCY_REQUEST_TIMEOUT_S + 5)
    second_thread.join(timeout=CONCURRENCY_REQUEST_TIMEOUT_S + 5)
    if errors:
        raise errors[0]
    assert not first_thread.is_alive() and not second_thread.is_alive()
    return results["first"], results["second"]


def test_auth_refresh_same_token(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    _, _, _, _, _, refresh_token = add_user()
    _delay_write(db_engine, "DELETE", "refresh_tokens", 0.2)

    def _refresh(_: int) -> requests.Response:
        return requests.post(
            LOCALHOST + "/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    assert _send_together(_refresh) == [200] + [401] * (PARALLEL_REQUESTS - 1)
    tokens = read_all_rows()["refresh_tokens"]
    assert len(tokens) == 1
    assert tokens[0].token != refresh_token


@pytest.mark.parametrize("revocation", ["delete_user", "change_password", "logout_all"])
def test_auth_refresh_vs_revocation(
    add_user: AddUser,
    db_engine: Engine,
    read_all_rows: ReadAllRows,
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
    add_user: AddUser,
    db_engine: Engine,
    read_all_rows: ReadAllRows,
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


def test_auth_operations_different_users(add_user: AddUser) -> None:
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

    expected = sorted(200 if i % 5 in (0, 1) else 204 for i in range(PARALLEL_REQUESTS))
    assert _send_together(_operate) == expected


@pytest.mark.parametrize("revocation", ["delete_user", "change_password", "logout_all"])
def test_revocation_blocks_auth_refresh(
    add_user: AddUser,
    db_engine: Engine,
    read_all_rows: ReadAllRows,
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
    assert refresh_resp.status_code == 401
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


@pytest.mark.parametrize("login_by", ["username", "email"])
@pytest.mark.parametrize("revocation", ["delete_user", "change_password"])
def test_revocation_blocks_auth_login(
    add_user: AddUser,
    db_engine: Engine,
    read_all_rows: ReadAllRows,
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
    assert login_resp.status_code == 401
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


def test_auth_login_by_email_vs_change_email(
    add_user: AddUser, db_engine: Engine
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
    assert login_resp.status_code == 401


def test_logout_all_blocks_delete_user(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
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
    assert delete_resp.status_code == 401
    users = read_all_rows()["users"]
    assert len(users) == 1
    assert users[0].is_deleted is False


def test_logout_all_blocks_change_email(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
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
    assert change_resp.status_code == 401
    users = read_all_rows()["users"]
    assert len(users) == 1
    assert users[0].email == initial_email


def test_delete_user_vs_sub_user_no_deadlock_and_no_stale_sub(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    _, _, _, _, token_a, _ = add_user()
    username_b, password_b, _, _, token_b, _ = add_user()
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"blocked-users": [username_b]},
            headers=auth_headers(token_a),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        ),
        204,
    )

    def _delete_b() -> requests.Response:
        return _send_revocation("delete_user", token_b, password_b)

    def _sub_b() -> requests.Response:
        return requests.patch(
            LOCALHOST + "/users/me",
            json={"sub-users": [username_b]},
            headers=auth_headers(token_a),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    delete_resp, sub_resp = _run_ordered_race(
        db_engine,
        "DELETE",
        "refresh_tokens",
        _delete_b,
        _sub_b,
        second_info_pattern="%FOR SHARE%",
    )

    assert delete_resp.status_code == 204
    assert sub_resp.status_code == 422
    rows = read_all_rows()
    assert rows["user_relations"] == []


def test_sub_user_vs_block_user_concurrent_keeps_single_relation(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    username_a, _, _, _, token_a, _ = add_user()
    username_b, _, _, _, _, _ = add_user()
    # Раунд 0 — вставка с пустого состояния, раунд 1 — переключение существующей строки.
    _delay_write(db_engine, "INSERT", "user_relations", 0.3)

    for _ in range(2):
        results = _run_barrier_requests(
            {
                "sub": lambda: requests.patch(
                    LOCALHOST + "/users/me",
                    json={"sub-users": [username_b]},
                    headers=auth_headers(token_a),
                    timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
                ),
                "block": lambda: requests.patch(
                    LOCALHOST + "/users/me",
                    json={"blocked-users": [username_b]},
                    headers=auth_headers(token_a),
                    timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
                ),
            }
        )

        assert results["sub"].status_code == 204
        assert results["block"].status_code == 204

        me_response = requests.get(
            LOCALHOST + "/users/me",
            params={"requested_data": ["sub_users", "blocked_users"]},
            headers=auth_headers(token_a),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(me_response, 200)
        me = me_response.json()
        assert set(me["sub_users"]).isdisjoint(me["blocked_users"])
        assert set(me["sub_users"]) | set(me["blocked_users"]) == {username_b}

        relations = [
            row
            for row in read_all_rows()["user_relations"]
            if row.username == username_a and row.target_username == username_b
        ]
        assert len(relations) == 1


def test_sub_tag_vs_block_tag_concurrent_keeps_single_relation(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    username_a, _, _, _, token_a, _ = add_user()
    _delay_write(db_engine, "INSERT", "tag_relations", 0.3)

    for _ in range(2):
        results = _run_barrier_requests(
            {
                "sub": lambda: requests.patch(
                    LOCALHOST + "/users/me",
                    json={"sub-tags": ["games"]},
                    headers=auth_headers(token_a),
                    timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
                ),
                "block": lambda: requests.patch(
                    LOCALHOST + "/users/me",
                    json={"blocked-tags": ["games"]},
                    headers=auth_headers(token_a),
                    timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
                ),
            }
        )

        assert results["sub"].status_code == 204
        assert results["block"].status_code == 204

        me_response = requests.get(
            LOCALHOST + "/users/me",
            params={"requested_data": ["sub_tags", "blocked_tags"]},
            headers=auth_headers(token_a),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(me_response, 200)
        me = me_response.json()
        assert set(me["sub_tags"]).isdisjoint(me["blocked_tags"])
        assert set(me["sub_tags"]) | set(me["blocked_tags"]) == {"games"}

        relations = [
            row
            for row in read_all_rows()["tag_relations"]
            if row.username == username_a and row.tag_name == "games"
        ]
        assert len(relations) == 1


def test_reciprocal_user_relations_no_deadlock(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    username_a, _, _, _, token_a, _ = add_user()
    username_b, _, _, _, token_b, _ = add_user()
    username_c, _, _, _, _, _ = add_user()
    _delay_write(db_engine, "INSERT", "user_relations", 0.2)
    results = _run_barrier_requests(
        {
            "a": lambda: requests.patch(
                LOCALHOST + "/users/me",
                json={
                    "nickname": "nick_a",
                    "sub-users": [username_b],
                    "blocked-users": [username_c],
                },
                headers=auth_headers(token_a),
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            ),
            "b": lambda: requests.patch(
                LOCALHOST + "/users/me",
                json={
                    "nickname": "nick_b",
                    "sub-users": [username_a],
                    "blocked-users": [username_c],
                },
                headers=auth_headers(token_b),
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            ),
        }
    )

    assert results["a"].status_code == 204
    assert results["b"].status_code == 204

    relations = {
        (row.username, row.target_username): row.relation_type
        for row in read_all_rows()["user_relations"]
    }
    assert relations[(username_a, username_b)] == "subscription"
    assert relations[(username_a, username_c)] == "blacklist"
    assert relations[(username_b, username_a)] == "subscription"
    assert relations[(username_b, username_c)] == "blacklist"


def test_users_me_patch_batch_opposite_order_no_deadlock(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
) -> None:
    username_a, _, _, _, token_a, _ = add_user()
    username_b, _, _, _, _, _ = add_user()
    username_c, _, _, _, _, _ = add_user()
    # Предварительно создаём строки связей: при ON DUPLICATE KEY UPDATE оба
    # потока сразу захватывают X-lock на первой строке и на второй упираются
    # друг в друга, если нет пред-блокировки в каноническом порядке.
    assert_ok(
        requests.patch(
            LOCALHOST + "/users/me",
            json={"sub-users": [username_b, username_c]},
            headers=auth_headers(token_a),
            timeout=REQUEST_TIMEOUT_S,
        ),
        204,
    )
    _delay_write(db_engine, "INSERT", "user_relations", 0.2)
    body_one: dict[str, object] = {"sub-users": [username_b, username_c]}
    body_two: dict[str, object] = {"blocked-users": [username_c, username_b]}
    results = _run_barrier_requests(
        {
            "one": lambda: requests.patch(
                LOCALHOST + "/users/me",
                json=body_one,
                headers=auth_headers(token_a),
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            ),
            "two": lambda: requests.patch(
                LOCALHOST + "/users/me",
                json=body_two,
                headers=auth_headers(token_a),
                timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
            ),
        }
    )

    assert results["one"].status_code == 204
    assert results["two"].status_code == 204

    me_response = requests.get(
        LOCALHOST + "/users/me",
        params={"requested_data": ["sub_users", "blocked_users"]},
        headers=auth_headers(token_a),
        timeout=REQUEST_TIMEOUT_S,
    )
    assert_ok(me_response, 200)
    me = me_response.json()
    assert set(me["sub_users"]).isdisjoint(me["blocked_users"])
    assert set(me["sub_users"]) | set(me["blocked_users"]) == {username_b, username_c}

    all_rows = read_all_rows()
    user_rels = [
        row for row in all_rows["user_relations"] if row.username == username_a
    ]
    assert len(user_rels) == 2


def test_users_post_same_email_different_usernames(read_all_rows: ReadAllRows) -> None:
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
    assert _send_together(_register) == [201] + [409] * (PARALLEL_REQUESTS - 1)
    emails = [row.email for row in read_all_rows()["users"]]
    assert emails.count("racer@test.test") == 1


def test_auth_logout_blocks_refresh(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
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
    assert refresh_resp.status_code == 401
    rows = read_all_rows()
    assert rows["access_tokens"] == []
    assert rows["refresh_tokens"] == []


def test_auth_refresh_vs_logout(
    add_user: AddUser, db_engine: Engine, read_all_rows: ReadAllRows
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
    assert [row.token for row in rows["access_tokens"]] == [new_tokens["access_token"]]
    assert [row.token for row in rows["refresh_tokens"]] == [
        new_tokens["refresh_token"]
    ]
    assert new_tokens["access_token"] != access_token
    assert new_tokens["refresh_token"] != refresh_token


@pytest.mark.parametrize("resource", ["articles", "comments"])
def test_delete_resource_concurrent(
    add_user: AddUser,
    add_article: AddArticle,
    add_comment: AddComment,
    db_engine: Engine,
    read_all_rows: ReadAllRows,
    resource: str,
) -> None:
    author_token = add_user()[4]
    article_id = add_article(author_token)
    comment_id = add_comment(author_token, article_id)
    _delay_write(db_engine, "UPDATE", resource, 0.2)
    path = f"/{resource}/{article_id if resource == 'articles' else comment_id}"

    def _delete(_: int) -> requests.Response:
        return requests.delete(
            LOCALHOST + path,
            headers=auth_headers(author_token),
            timeout=CONCURRENCY_REQUEST_TIMEOUT_S,
        )

    assert _send_together(_delete) == [204] * PARALLEL_REQUESTS
    rows = read_all_rows()[resource]
    assert len(rows) == 1
    assert rows[0].is_deleted is True
