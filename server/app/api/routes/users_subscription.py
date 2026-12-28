"""
Этот файл служит для хранения API-методов пути /users/{username}/subscription:
подписка на пользователя как ресурс, который создаётся через PUT и снимается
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
        path="/users/<username>/subscription",
        method="put",
        operation_id="users_subscription_put",
        summary="Подписаться на пользователя",
        tag="users",
        auth="required",
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.NotFound),
    )
)

register_contract(
    RouteContract(
        path="/users/<username>/subscription",
        method="delete",
        operation_id="users_subscription_delete",
        summary="Отписаться от пользователя",
        tag="users",
        auth="required",
        success_status=204,
        error_types=(ErrorType.NotFound,),
    )
)


@app.route("/users/<username>/subscription", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_subscription_put(username: str) -> ResponseReturnValue:
    """Подписывает авторизованного пользователя на пользователя username.

    Принимает:
        - username (str, в пути) — username пользователя, на которого оформляется
          подписка (регистронезависим).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, кто подписывается.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры, тело
          запроса или `username` содержит NUL-байт / некорректный Unicode.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если вызывающий пытается подписаться на себя.
        - 404 /errors/not-found — если целевой пользователь не существует или
          удалён.

    Контракт:
        Идемпотентен: повторный вызов ничего не меняет и тоже отдаёт 204.
        Существующая блокировка этого же пользователя снимается автоматически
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
        status = user.sub_user(session, current_username, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204


@app.route("/users/<username>/subscription", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_subscription_delete(username: str) -> ResponseReturnValue:
    """Снимает подписку авторизованного пользователя на пользователя username.

    Принимает:
        - username (str, в пути) — username пользователя, от которого
          отписываются (регистронезависим).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чья подписка снимается.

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
        Идемпотентен: если подписки нет (включая вызов на самого себя), это не
        ошибка, ответ тоже 204. Активная блокировка этого пользователя не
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
        status = user.unsub_user(session, current_username, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
