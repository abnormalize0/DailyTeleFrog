"""
Этот файл служит для хранения API-методов пути /users/{username}/blacklist:
блокировка пользователя как ресурс, который создаётся через PUT и снимается
через DELETE (см. decisions/0024-subscriptions-and-blacklists-rest-api.md).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import user
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..shared import (
    app,
    get_session,
    problem_response,
    require_auth,
    require_no_params,
    validate_path_text,
)

register_contract(
    RouteContract(
        path="/users/<username>/blacklist",
        method="put",
        operation_id="users_blacklist_put",
        summary="Заблокировать пользователя",
        tag="users",
        auth="required",
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.NotFound),
    )
)

register_contract(
    RouteContract(
        path="/users/<username>/blacklist",
        method="delete",
        operation_id="users_blacklist_delete",
        summary="Снять блокировку с пользователя",
        tag="users",
        auth="required",
        success_status=204,
        error_types=(ErrorType.NotFound,),
    )
)


@app.route("/users/<username>/blacklist", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_blacklist_put(username: str) -> ResponseReturnValue:
    """Блокирует пользователя username для авторизованного пользователя.

    Принимает:
        - username (str, в пути) — username блокируемого пользователя
          (регистронезависим).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, кто блокирует.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры, тело
          запроса или `username` содержит NUL-байт / некорректный Unicode.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если вызывающий пытается заблокировать себя.
        - 404 /errors/not-found — если целевой пользователь не существует или
          удалён.

    Контракт:
        Идемпотентен: повторный вызов ничего не меняет и тоже отдаёт 204.
        Существующая подписка на этого же пользователя снимается автоматически
        (подписка и блокировка взаимоисключающие).
    """
    error = require_no_params() or validate_path_text("username", username)
    if error:
        return error
    with get_session() as session:
        current_username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if current_username is None:
            raise RuntimeError("Unreachable")
        status = user.block_user(session, current_username, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204


@app.route("/users/<username>/blacklist", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_blacklist_delete(username: str) -> ResponseReturnValue:
    """Снимает блокировку пользователя username для авторизованного пользователя.

    Принимает:
        - username (str, в пути) — username пользователя, с которого снимается
          блокировка (регистронезависим).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чья блокировка снимается.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры, тело
          запроса или `username` содержит NUL-байт / некорректный Unicode.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 404 /errors/not-found — если целевой пользователь не существует или
          удалён.

    Контракт:
        Идемпотентен: если блокировки нет (включая вызов на самого себя), это не
        ошибка, ответ тоже 204. Активная подписка на этого пользователя не
        затрагивается.
    """
    error = require_no_params() or validate_path_text("username", username)
    if error:
        return error
    with get_session() as session:
        current_username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if current_username is None:
            raise RuntimeError("Unreachable")
        status = user.unblock_user(session, current_username, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
