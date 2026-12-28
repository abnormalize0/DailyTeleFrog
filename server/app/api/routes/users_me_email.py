"""
Этот файл служит для хранения API-метода PUT /users/me/email — смена email с
подтверждением текущим паролем.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import UsersMeEmailPutRequest
from ..shared import app, get_session, parse_body, problem_response, require_auth

register_contract(
    RouteContract(
        path="/users/me/email",
        method="put",
        operation_id="users_me_email_put",
        summary="Изменить email текущего пользователя",
        tag="users",
        auth="required",
        body_model=UsersMeEmailPutRequest,
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.Conflict),
    )
)


@app.route("/users/me/email", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_me_email_put() -> ResponseReturnValue:
    """Меняет email авторизованного пользователя.

    Принимает (JSON-тело запроса, см. schemas.UsersMeEmailPutRequest):
        - password (str, обязательно) — текущий пароль пользователя: одного
          токена недостаточно, чтобы украденная сессия не могла сменить почту.
        - email (str, обязательно) — новый адрес электронной почты.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чей email меняется.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.UsersMeEmailPutRequest.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если password не совпадает с текущим паролем
          пользователя.
        - 409 /errors/conflict — если email занят другим пользователем.

    Контракт:
        Email обновляется, только если password указан верно. Повторная передача
        собственного текущего email (в том числе в другом регистре) не считается
        ошибкой (идемпотентность PUT). Открытые сессии пользователя при смене
        email не отзываются (см. decisions/0012-account-security.md).
    """
    payload, error = parse_body(UsersMeEmailPutRequest)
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
        status = backend.change_email(
            session,
            payload.password,
            payload.email,
            username,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
