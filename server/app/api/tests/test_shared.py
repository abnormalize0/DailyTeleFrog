"""
Unit-тесты `app/api/shared.py`: авторизация (`require_auth`, `optional_auth`,
`lock_user=True` под `READ COMMITTED`), обработка HTTP-ошибок Flask (404/405),
`parse_body`/`parse_query`/`require_no_params` и ограничения списков.
"""

import threading
import time

from flask import Response
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import schemas, shared
from app.conftest import CommitRows
from app.db import auth, rows, scheme
from app.request_status import ErrorType
from app.tests.helpers import user_row


def test_error_response_and_flask_problem_handlers() -> None:
    errors = [{"pointer": "/title", "detail": "is required"}]
    response = shared.error_response(ErrorType.InvalidParameters, "Bad", errors)
    assert response.status_code == 422
    assert response.get_json(force=True)["errors"] == errors

    client = shared.app.test_client()
    not_found = client.get("/no-such-path")
    assert not_found.status_code == 404
    assert not_found.content_type == "application/problem+json"
    assert not_found.get_json(force=True)["type"] == "about:blank"

    wrong_method = client.post("/static/none", data="")
    assert wrong_method.status_code == 405
    assert "GET" in wrong_method.headers["Allow"]


def test_bearer_token_and_auth_helpers(session: Session) -> None:
    with shared.app.test_request_context(headers={"Authorization": "Bearer abc"}):
        assert shared.get_bearer_token() == "abc"
    for bad in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}):
        with shared.app.test_request_context(headers=bad):
            assert shared.get_bearer_token() == ""

    with shared.app.test_request_context():
        assert shared.optional_auth(None) == (None, None)

    for bad_header in (
        "",
        "Bearer",
        "Bearer ",
        "Basic tok",
        "bearer tok",
        "Bearer unknown",
    ):
        with shared.app.test_request_context(headers={"Authorization": bad_header}):
            u_req, r_req = shared.require_auth(session)
            u_opt, r_opt = shared.optional_auth(session)
        assert u_req is None and r_req is not None and r_req.status_code == 401
        assert u_opt is None and r_opt is not None and r_opt.status_code == 401


def test_parse_body_query_and_require_no_params_edge_cases() -> None:
    # Неверный Content-Type / битый JSON / не-объект дают 400.
    for kwargs in (
        {"data": "{bad", "content_type": "application/json"},
        {"json": [1, 2]},
        {"data": "plain", "content_type": "text/plain"},
    ):
        with shared.app.test_request_context("/", method="POST", **kwargs):
            parsed, resp = shared.parse_body(schemas.UsersMePatchRequest)
        assert parsed is None and resp is not None and resp.status_code == 400

    # Пустой JSON-объект валиден для схемы со всеми опциональными полями.
    with shared.app.test_request_context("/", method="POST", json={}):
        parsed_ok, resp_ok = shared.parse_body(schemas.UsersMePatchRequest)
    assert resp_ok is None and parsed_ok is not None

    # Неизвестное поле с невалидным Unicode-ключом -> 422 на корневом pointer "".
    with shared.app.test_request_context("/", method="POST", json={"bad\ud800key": 1}):
        parsed_u, resp_u = shared.parse_body(schemas.UsersMePatchRequest)
    assert parsed_u is None and resp_u is not None and resp_u.status_code == 422
    assert resp_u.get_json(force=True)["errors"] == [
        {"pointer": "", "detail": "unknown field name must be valid Unicode text"}
    ]

    # Query-параметры на body-методе и тело на query-методе отклоняются с 422.
    with shared.app.test_request_context("/?extra=1", method="POST", json={}):
        _, resp_q = shared.parse_body(schemas.UsersMePatchRequest)
    assert resp_q is not None and resp_q.status_code == 422

    with shared.app.test_request_context("/", method="GET", json={"a": 1}):
        _, resp_b = shared.parse_query(schemas.ArticlesNewGetQuery)
    assert resp_b is not None and resp_b.status_code == 422

    # require_no_params отклоняет и query, и тело.
    with shared.app.test_request_context("/"):
        assert shared.require_no_params() is None
    with shared.app.test_request_context("/?a=1"):
        r1 = shared.require_no_params()
        assert r1 is not None and r1.status_code == 422
    with shared.app.test_request_context("/", method="POST", data="raw"):
        r2 = shared.require_no_params()
        assert r2 is not None and r2.status_code == 422

    # Дублирование скалярных query-параметров и превышение max_items.
    with shared.app.test_request_context("/?limit=1&limit=2"):
        _, resp_dup = shared.parse_query(schemas.ArticlesNewGetQuery)
    assert resp_dup is not None and resp_dup.status_code == 422
    assert resp_dup.get_json(force=True)["errors"] == [
        {"pointer": "/limit", "detail": "must not be repeated"}
    ]

    too_many = "&".join("requested_data=rating" for _ in range(13))
    with shared.app.test_request_context(f"/?{too_many}"):
        _, resp_max = shared.parse_query(schemas.UsersMeGetQuery)
    assert resp_max is not None and resp_max.status_code == 422
    assert resp_max.get_json(force=True)["errors"] == [
        {"pointer": "/requested_data", "detail": "must contain at most 12 items"}
    ]


def _wait_for_lock_wait(db_engine: Engine, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    query = text(
        "SELECT COUNT(*) FROM information_schema.processlist "
        "WHERE ID != CONNECTION_ID() AND COMMAND = 'Query' AND INFO LIKE '%FOR UPDATE%'"
    )
    while time.monotonic() < deadline:
        with db_engine.connect() as conn:
            if (conn.execute(query).scalar() or 0) > 0:
                return
        time.sleep(0.01)
    pytest.fail("Timed out waiting for concurrent session to hit FOR UPDATE lock")


def test_require_auth_lock_user_holds_row_lock(
    db_engine: Engine, commit_rows: CommitRows
) -> None:
    commit_rows(user_row("frog"))
    commit_rows(
        scheme.AccessToken(
            token=auth.hash_token("tok_lock"),
            username="frog",
            expires_at=round(time.time() * 1000) + 60_000,
        )
    )
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    with Session(rc_engine) as rc_session, Session(rc_engine) as probe_session:
        with shared.app.test_request_context(
            headers={"Authorization": "Bearer tok_lock"}
        ):
            username, response = shared.require_auth(rc_session, lock_user=True)
        assert username == "frog" and response is None
        with pytest.raises(OperationalError):
            probe_session.execute(
                text(
                    "SELECT username FROM users "
                    "WHERE username = 'frog' FOR UPDATE NOWAIT"
                )
            )
        rc_session.rollback()


@pytest.mark.parametrize("revocation", ["revoke_tokens", "delete_user"])
def test_require_auth_lock_user_rejects_concurrent_revocation(
    db_engine: Engine, commit_rows: CommitRows, revocation: str
) -> None:
    commit_rows(user_row("frog"))
    commit_rows(
        scheme.AccessToken(
            token=auth.hash_token("tok_race"),
            username="frog",
            expires_at=round(time.time() * 1000) + 60_000,
        )
    )
    rc_engine = db_engine.execution_options(isolation_level="READ COMMITTED")
    result: dict[str, tuple[str | None, Response | None]] = {}
    errors: list[Exception] = []

    def _run_require_auth() -> None:
        try:
            with Session(rc_engine) as rc_session:
                with shared.app.test_request_context(
                    headers={"Authorization": "Bearer tok_race"}
                ):
                    result["auth"] = shared.require_auth(rc_session, lock_user=True)
                rc_session.rollback()
        except (SQLAlchemyError, RuntimeError) as exc:
            errors.append(exc)

    with Session(rc_engine) as rival_session:
        thread = threading.Thread(target=_run_require_auth)
        try:
            rows.lock_user(rival_session, "frog")
            thread.start()
            _wait_for_lock_wait(db_engine)
            if revocation == "revoke_tokens":
                auth.revoke_all_tokens(rival_session, "frog")
            else:
                target = rival_session.get(scheme.User, "frog")
                assert target is not None
                target.is_deleted = True
            rival_session.commit()
        finally:
            rival_session.rollback()
            if thread.ident is not None:
                thread.join(timeout=10)

    if errors:
        raise errors[0]
    assert not thread.is_alive()
    username, response = result["auth"]
    assert username is None and response is not None and response.status_code == 401
    assert response.get_json(force=True)["detail"] == "Missing or invalid token"
