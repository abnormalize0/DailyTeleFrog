"""
Этот файл служит для хранения API-метода PUT /users/me/password — смена пароля.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import UsersMePasswordPutRequest
from ..shared import app, get_session, parse_body, problem_response, require_auth

register_contract(
    RouteContract(
        path="/users/me/password",
        method="put",
        operation_id="users_me_password_put",
        summary="Изменить пароль текущего пользователя",
        tag="users",
        auth="required",
        body_model=UsersMePasswordPutRequest,
        success_status=204,
        error_types=(ErrorType.Forbidden,),
    )
)


@app.route("/users/me/password", methods=["PUT"])
@safe_api
@log_request
@log.timer(config.log_server_api)
def api_users_me_password_put() -> ResponseReturnValue:
    """Меняет пароль авторизованного пользователя.

    Принимает (JSON-тело запроса, см. schemas.UsersMePasswordPutRequest):
        - previous_password (str, обязательно) — текущий пароль пользователя.
        - new_password (str, обязательно) — новый пароль.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чей пароль меняется.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.UsersMePasswordPutRequest.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если previous_password не совпадает с текущим
          паролем пользователя.

    Контракт:
        Пароль обновляется, только если previous_password верно указан. Новый пароль
        хешируется перед сохранением (PBKDF2-HMAC-SHA256), как и при регистрации.
        При успехе отзываются все access и refresh токены пользователя, включая
        тот, которым был выполнен этот запрос — все устройства/вкладки должны
        авторизоваться заново через /auth/login.
    """
    payload, error = parse_body(UsersMePasswordPutRequest)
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
        status = backend.change_password(
            session,
            payload.previous_password,
            payload.new_password,
            username,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
