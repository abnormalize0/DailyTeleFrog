"""
Этот файл служит для хранения API-метода PUT /users/me/email — смена email с
подтверждением текущим паролем.
"""

from flask.typing import ResponseReturnValue

from ... import backend
from ... import config
from ... import log
from .. import api_info
from ..shared import (
    app,
    get_session,
    problem_response,
    read_body,
    require_auth,
)


@app.route("/users/me/email", methods=["PUT"])
@log.safe_api
@log.log_request
@log.timer(config.log_server_api)
def api_users_me_email_put() -> ResponseReturnValue:
    """Меняет email авторизованного пользователя.

    Принимает (JSON-тело запроса, см. api_info.users_me_email_put):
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
          api_info.users_me_email_put.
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
    parameters, error = read_body(api_info.users_me_email_put)
    if error:
        return error
    with get_session() as session:
        # lock_user=True сериализует смену email с параллельными logout-all,
        # сменой пароля и удалением аккаунта, исключая TOCTOU по отозванному токену.
        username, auth_error = require_auth(session, lock_user=True)
        if auth_error:
            session.rollback()
            return auth_error
        status = backend.change_email(
            session,
            parameters["password"],
            parameters["email"],
            username,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
