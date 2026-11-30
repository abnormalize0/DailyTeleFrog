"""
Этот файл служит для хранения API-метода POST /auth/logout — отзыв токенов
текущей сессии.
"""

from flask.typing import ResponseReturnValue

from ... import backend
from ... import config
from ... import log
from .. import api_info
from ..shared import (
    app,
    get_bearer_token,
    get_session,
    problem_response,
    read_body,
    require_auth,
)


@app.route("/auth/logout", methods=["POST"])
@log.safe_api
@log.log_request
@log.timer(config.log_server_api)
def api_auth_logout_post() -> ResponseReturnValue:
    """Завершает текущую сессию: отзывает access и refresh токены.

    Принимает (JSON-тело запроса, см. api_info.auth_logout_post):
        - refresh_token (str, обязательно) — refresh token текущей сессии.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        access token текущей сессии.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          api_info.auth_logout_post.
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
    parameters, error = read_body(api_info.auth_logout_post)
    if error:
        return error
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error:
            return auth_error
        status = backend.logout(
            session, username, get_bearer_token(), parameters["refresh_token"]
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
