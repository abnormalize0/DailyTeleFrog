"""
Этот файл служит для хранения API-метода POST /auth/logout — отзыв токенов
текущей сессии.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import AuthLogoutPostRequest
from ..shared import (
    app,
    get_bearer_token,
    get_session,
    parse_body,
    problem_response,
    require_auth,
)

register_contract(
    RouteContract(
        path="/auth/logout",
        method="post",
        operation_id="auth_logout_post",
        summary="Выйти из текущей сессии",
        tag="auth",
        auth="required",
        body_model=AuthLogoutPostRequest,
        success_status=204,
        error_types=(ErrorType.Forbidden,),
    )
)


@app.route("/auth/logout", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_auth_logout_post() -> ResponseReturnValue:
    """Завершает текущую сессию: отзывает access и refresh токены.

    Принимает (JSON-тело запроса, см. schemas.AuthLogoutPostRequest):
        - refresh_token (str, обязательно) — refresh token текущей сессии.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        access token текущей сессии.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.AuthLogoutPostRequest.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          access token не найден или истёк.
        - 403 /errors/forbidden — если переданный refresh_token принадлежит
          другому пользователю (ни один токен не отзывается).

    Контракт:
        Отзываются только переданные access_token/refresh_token (одна сессия);
        остальные сессии пользователя на других устройствах продолжают работать.
        Если переданный refresh_token уже отсутствует в БД (например, отозван
        ранее или заменён через /auth/refresh), свой access_token всё равно
        отзывается и метод отвечает 204. Если же refresh_token принадлежит
        другому пользователю (даже истёкший), метод отвечает 403 и не отзывает
        ни один токен.
    """
    payload, error = parse_body(AuthLogoutPostRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session, lock_user=True)
        if auth_error is not None:
            session.rollback()
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = backend.logout(
            session, username, get_bearer_token(), payload.refresh_token
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
